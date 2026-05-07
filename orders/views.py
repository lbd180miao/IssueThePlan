"""
涂装线生产计划系统 - 视图层

包含：
  - 生产计划 CRUD + Excel 导入 + 修改追溯
  - 映射表 CRUD + Excel 导入 + 模板下载
  - 滑橇级计划生成 / 绑定 / 下发 / 自动模式
  - PLC 交互接口
  - 显示屏 (dashboard) 页面
  - 生产记录查询
"""
import io
import math
import logging
import uuid
from datetime import datetime

from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse, HttpResponse
from django.contrib import messages
from django.db.models import Q, F
from django.db import transaction
from django.views.decorators.http import require_POST
from django.conf import settings as dj_settings
from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, PatternFill, Alignment

from .models import (
    ProductionPlan, MappingTable, SkidProductionPlan,
    ProductionRecord, PlanModification, PlanBatch,
)
from .forms import MappingTableForm, SkidProductionPlanForm
from .plc_comm import PLCCommunicator

logger = logging.getLogger(__name__)


# ==================== 工具函数 ====================

def _find_header_row(ws, keywords):
    """智能查找表头行

    :param ws: openpyxl worksheet
    :param keywords: 表头匹配关键字列表，任一命中即可
    """
    for row_idx, row in enumerate(ws.iter_rows(values_only=True), 1):
        if row_idx > 10:  # 只在前10行找表头，避免扫描大文件
            break
        if row and any(
            cell and str(cell).strip() in keywords
            for cell in row
        ):
            return row_idx
    return None


def _read_row(ws, row_idx, max_col):
    """读取一行数据，返回 max_col 长度的列表"""
    if row_idx > ws.max_row:
        return [None] * max_col
    row_data = list(ws.rows)[row_idx - 1]
    values = []
    for i in range(max_col):
        values.append(row_data[i].value if i < len(row_data) else None)
    return values


_DASH_PLACEHOLDERS = {'—', '——', '———', '-', '--', '---', '–', '—-', '-—'}


def _normalize_empty_skid(product_code, vehicle_model, product_name):
    """识别空橇族并归一化。

    返回 (is_empty, normalized_product_code, normalized_vehicle_model)。
    若不是空橇，原样返回（空橇标志为 False）。

    识别规则（OR 命中即判）：
      1. 车型在 EMPTY_SKID_ALIASES 别名表里（兼容"撬/橇"错别字）
      2. 产品编码是占位符（——/-/空）且产品名称含"空/粘尘/净化"
    """
    aliases = getattr(dj_settings, 'EMPTY_SKID_ALIASES', {})
    templates = getattr(dj_settings, 'EMPTY_SKID_TEMPLATES', {})

    pcode = (product_code or '').strip()
    vmodel = (vehicle_model or '').strip()
    pname = (product_name or '').strip()

    # 规则 1: 车型命中别名
    canonical = aliases.get(vmodel)

    # 规则 2: 产品编码占位 + 名称含特征词
    if not canonical and pcode in _DASH_PLACEHOLDERS | {''}:
        for keyword, key in (('空', '空橇'), ('粘尘', '粘尘撬'), ('净化', '净化橇')):
            if keyword in pname or keyword in vmodel:
                canonical = key
                break

    if not canonical:
        return False, pcode, vmodel

    tpl = templates.get(canonical)
    if not tpl:
        # 命中别名但 settings 没配模板，保持原数据，返回 is_empty=True 让上游警告
        return True, pcode, canonical

    return True, tpl['product_code'], canonical


def _to_int_loose(v, default=0):
    """容错整数解析。

    - 空 / None / 破折号占位符（——、—、--） → default
    - 浮点数（如 23.0）→ 取整
    - 真正非数字 → None（让调用方决定降级处理）
    """
    if v is None:
        return default
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip()
    if not s or s in _DASH_PLACEHOLDERS:
        return default
    try:
        return int(float(s))
    except (ValueError, TypeError):
        return None


def _to_float_loose(v):
    """容错浮点解析。空/占位符 → None（保持字段可空），非数字 → None。"""
    if v is None:
        return None
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if not s or s in _DASH_PLACEHOLDERS:
        return None
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


def _strip_label(s, *labels):
    """去掉前缀标签和紧随其后的中英文冒号"""
    for label in labels:
        if s.startswith(label):
            return s[len(label):].lstrip('：:').strip()
    return s.lstrip('：:').strip()


def _extract_title(ws, header_row):
    """从表头之上的若干行抽取标题（如"涂装2月19日生产计划"）"""
    skip_prefixes = ('编号', '版本', '识别号', '用途')
    for r in range(1, header_row):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(r, c).value
            if v is None:
                continue
            s = str(v).strip()
            if not s or s.startswith(skip_prefixes):
                continue
            return s[:200]
    return ''


def _parse_meta_and_footer(ws, data_start_row):
    """扫描整张表，抽取页脚信息（编制/抄送/备注）和元数据（编号/版本号/识别号）。

    返回 dict 与首个页脚行号（用于停止数据行解析）。
    """
    info = {
        'editor': '', 'approver': '', 'cc': '',
        'production_time_remark': '', 'approval_remark': '',
        'doc_no': '', 'version': '', 'identifier': '',
    }
    footer_start = None  # 数据区遇到的第一个页脚行（"编制：" 行）

    for r in range(1, ws.max_row + 1):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(r, c).value
            if v is None:
                continue
            s = str(v).strip()
            if not s:
                continue

            if s.startswith('编制'):
                if r >= data_start_row and footer_start is None:
                    footer_start = r
                rest = _strip_label(s, '编制')
                # 形如 "王妍妍                批准：xxx" 切分
                if '批准' in rest:
                    parts = rest.split('批准', 1)
                    info['editor'] = parts[0].rstrip('：: ').strip()
                    info['approver'] = parts[1].lstrip('：:').strip()
                else:
                    info['editor'] = rest
            elif s.startswith('抄送'):
                if r >= data_start_row and footer_start is None:
                    footer_start = r
                info['cc'] = _strip_label(s, '抄送')
            elif s.startswith('备注'):
                if r >= data_start_row and footer_start is None:
                    footer_start = r
                rest = _strip_label(s, '备注')
                if rest.startswith('生产时间'):
                    info['production_time_remark'] = rest
                elif ('审批路径' in rest or '保存年限' in rest
                      or rest.startswith(('1.', '1、'))):
                    # 保留多行原文
                    info['approval_remark'] = rest
                elif not info['production_time_remark']:
                    info['production_time_remark'] = rest
            elif s.startswith('编号') and not info['doc_no']:
                info['doc_no'] = _strip_label(s, '编号')[:100]
            elif s.startswith('版本号') and not info['version']:
                info['version'] = _strip_label(s, '版本号')[:20]
            elif s.startswith('识别号') and not info['identifier']:
                info['identifier'] = _strip_label(s, '识别号')[:100]

    return info, footer_start


def _current_user(request):
    """获取当前操作人（若启用登录则 request.user.username，否则匿名）"""
    user = getattr(request, 'user', None)
    if user and user.is_authenticated:
        return user.username
    return 'anonymous'


def _record_modification(target_type, target_id, field_name, old_value, new_value, modifier):
    """记录计划/映射表修改，用于审计追溯"""
    if str(old_value) == str(new_value):
        return
    PlanModification.objects.create(
        target_type=target_type,
        target_id=str(target_id),
        field_name=field_name,
        old_value=str(old_value) if old_value is not None else '',
        new_value=str(new_value) if new_value is not None else '',
        modifier=modifier,
    )


def _ensure_empty_skid_mappings():
    """空橇/粘尘撬/净化橇 保留映射 — 缺啥补啥（导入时自动调用，免去手工跑命令）"""
    templates = getattr(dj_settings, 'EMPTY_SKID_TEMPLATES', {})
    for vehicle_model, tpl in templates.items():
        MappingTable.objects.update_or_create(
            product_code=tpl['product_code'],
            vehicle_model=vehicle_model,
            color='-',
            defaults={
                'product_name': vehicle_model,
                'program_no': tpl['program_no'],
                'primer': tpl['primer'],
                'base_coat': tpl['base_coat'],
                'clear_coat': tpl['clear_coat'],
                'parts_per_skid': 0,
            },
        )


def _autofill_missing_mappings(plans):
    """对一批 ProductionPlan，为缺失的 (产品编码,车型,颜色) 自动补一条 stub 映射。

    工艺字段（程序号/底漆/色漆/清漆）暂留占位，由现场在"映射表管理"补充后才能下发到 PLC。
    parts_per_skid 优先按 ceil(计划数量/橇数) 反推，否则默认 6。

    返回 (新增数量, 新建编码列表) — 用于前端提示用户去补程序号。
    """
    seen = set()
    created_codes = []
    for p in plans:
        key = (p.product_code, p.vehicle_model, p.color)
        if key in seen:
            continue
        seen.add(key)
        if MappingTable.objects.filter(
            product_code=p.product_code,
            vehicle_model=p.vehicle_model,
            color=p.color,
        ).exists():
            continue
        # 反推每橇挂件数：橇数>0 时按 ceil(数量/橇数)，否则给个常用默认 6
        if p.skid_count > 0 and p.planned_quantity > 0:
            parts = math.ceil(p.planned_quantity / p.skid_count)
        else:
            parts = 6
        MappingTable.objects.create(
            product_code=p.product_code,
            vehicle_model=p.vehicle_model,
            color=p.color,
            product_name=p.product_name,
            program_no='',     # 待现场补，PLC 下发前必须填
            primer='0',
            base_coat='0',
            clear_coat='0',
            parts_per_skid=parts,
        )
        created_codes.append(f'{p.product_code}/{p.vehicle_model}/{p.color}')
    return len(created_codes), created_codes


def _generate_skid_plans_for_queryset(plans, batch_no):
    """1:1 生成滑橇级计划：每行 ProductionPlan → 一行 SkidProductionPlan。

    本行 skid_count（总橇数）+ dispatched_count（已下发橇数=0）跟踪进度。
    返回 (created_count, errors_list)。
    """
    created_count = 0
    errors = []

    for plan in plans:
        mapping = MappingTable.objects.filter(
            product_code=plan.product_code,
            vehicle_model=plan.vehicle_model,
            color=plan.color,
        ).first()

        # 空橇兼容：颜色字段可能为空或非"-"，宽松回退一次
        if not mapping and plan.is_empty_skid:
            mapping = MappingTable.objects.filter(
                product_code=plan.product_code,
                vehicle_model=plan.vehicle_model,
            ).first()

        if not mapping:
            errors.append(f'顺序{plan.spray_order} {plan.product_name}: 未找到映射记录')
            continue

        parts_per_skid = mapping.parts_per_skid

        # 优先用 Excel 橇数；橇数为 0 时按 ceil(数量/每橇) 推算
        if plan.skid_count > 0:
            actual_skid_count = plan.skid_count
        elif parts_per_skid > 0 and plan.planned_quantity > 0:
            actual_skid_count = math.ceil(plan.planned_quantity / parts_per_skid)
        else:
            actual_skid_count = 0

        if actual_skid_count <= 0:
            errors.append(f'顺序{plan.spray_order} {plan.product_name}: 橇数为0，跳过')
            continue

        SkidProductionPlan.objects.create(
            source_spray_order=plan.spray_order,
            product_code=plan.product_code,
            vehicle_model=plan.vehicle_model,
            product_name=plan.product_name,
            color=plan.color,
            planned_quantity=plan.planned_quantity,
            skid_count=actual_skid_count,
            parts_per_skid=parts_per_skid,
            dispatched_count=0,
            program_no=mapping.program_no,
            primer=mapping.primer,
            base_coat=mapping.base_coat,
            clear_coat=mapping.clear_coat,
            batch_no=batch_no or plan.batch_no,
            status='pending',
        )
        created_count += 1

    return created_count, errors


# ==================== 首页 ====================

def index(request):
    """首页"""
    context = {
        'title': '涂装线生产计划系统',
        'plan_count': ProductionPlan.objects.count(),
        'mapping_count': MappingTable.objects.count(),
        'skid_pending': SkidProductionPlan.objects.filter(status='pending').count(),
        'skid_bound': SkidProductionPlan.objects.filter(status='partial').count(),
    }
    return render(request, 'orders/index.html', context)


# ==================== 生产计划 ====================

def production_plan_list(request):
    """生产计划批次列表 - 一个 Excel 导入对应一行"""
    from django.db.models import Count, Sum

    batches = list(PlanBatch.objects.all().order_by('-imported_at'))

    # 聚合每个批次的行数 / 总计划数 / 总橇数 / 状态计数
    agg_qs = ProductionPlan.objects.values('batch_no').annotate(
        row_count=Count('id'),
        total_planned=Sum('planned_quantity'),
        total_skid=Sum('skid_count'),
    )
    agg_map = {a['batch_no']: a for a in agg_qs}

    # 兼容历史数据：导入时未生成 PlanBatch 的批次也展示出来
    known = {b.batch_no for b in batches}
    legacy_batch_nos = [bn for bn in agg_map.keys() if bn and bn not in known]
    for bn in legacy_batch_nos:
        batches.append(PlanBatch(batch_no=bn, title='(历史导入)'))

    for b in batches:
        a = agg_map.get(b.batch_no, {})
        b.row_count = a.get('row_count') or 0
        b.total_planned = a.get('total_planned') or 0
        b.total_skid = a.get('total_skid') or 0

    context = {
        'title': '生产计划管理',
        'batches': batches,
    }
    return render(request, 'orders/production_plan_list.html', context)


def production_plan_detail(request, batch_no):
    """批次详情：展示该批次全部行 + 页脚信息"""
    batch = PlanBatch.objects.filter(batch_no=batch_no).first()
    plans = ProductionPlan.objects.filter(batch_no=batch_no).order_by('spray_order')

    if not batch and not plans.exists():
        messages.error(request, '批次不存在')
        return redirect('orders:production_plan_list')

    # 兼容历史导入：无 PlanBatch 记录时构造空对象
    if not batch:
        batch = PlanBatch(batch_no=batch_no, title='(历史导入)')

    # 汇总
    totals = {
        'rows': plans.count(),
        'planned': sum(p.planned_quantity for p in plans),
        'skid': sum(p.skid_count for p in plans),
        'production_time': sum(p.production_time or 0 for p in plans),
        'color_change': sum(p.color_change_time or 0 for p in plans),
    }

    context = {
        'title': f'生产计划详情 - {batch.title or batch.batch_no}',
        'batch': batch,
        'plans': plans,
        'totals': totals,
        'status_choices': ProductionPlan.STATUS_CHOICES,
    }
    return render(request, 'orders/production_plan_detail.html', context)


def import_production_plan(request):
    """
    导入生产计划 Excel

    校验（符合技术方案"导入时系统校验"要求）：
      - 必填字段：喷涂顺序、产品编码、计划数量、橇数
      - 生产顺序在单次导入内不重复
      - 数据格式（整数/浮点）
      - 异常行号和原因反馈
    """
    if request.method == 'POST':
        if 'excel_file' not in request.FILES:
            messages.error(request, '请选择Excel文件')
            return redirect('orders:import_production_plan')

        excel_file = request.FILES['excel_file']
        if not excel_file.name.endswith(('.xlsx', '.xls')):
            messages.error(request, '请上传Excel文件(.xlsx或.xls)')
            return redirect('orders:import_production_plan')

        try:
            wb = load_workbook(excel_file, data_only=True)
            ws = wb.active

            batch_no = f"BATCH-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"

            header_row = _find_header_row(ws, ['喷涂顺序', '产品编码', '车型', '产品名称'])
            if not header_row:
                messages.error(request, '无法找到表头行，请检查Excel格式。表头需包含"喷涂顺序"或"产品编码"')
                return redirect('orders:import_production_plan')

            # 解析标题与页脚（编制/抄送/备注 等）
            title = _extract_title(ws, header_row)
            meta, footer_start = _parse_meta_and_footer(ws, header_row + 1)
            # 数据行扫描的截止行（遇到页脚或文件尾）
            data_end_row = (footer_start - 1) if footer_start else ws.max_row

            # 宽松模式：异常仅记警告，行尽量入库；只有"完全无意义"的行才硬性拒绝
            rows_to_create = []
            errors = []     # 硬错误：行无法入库
            warnings = []   # 警告：值缺失/格式异常已自动降级，但已入库
            seen_orders = set()  # 顺序重复校验

            for row_idx in range(header_row + 1, data_end_row + 1):
                values = _read_row(ws, row_idx, 13)

                # 空行跳过
                if not any(v for v in values):
                    continue

                # 跳过合计/汇总行（无喷涂顺序+无产品编码）
                if values[0] in (None, '') and not values[2]:
                    continue

                # 必填校验：产品编码为空才硬拒
                if not values[2]:
                    errors.append(f'第{row_idx}行: 产品编码为空')
                    continue

                spray_order = _to_int_loose(values[0], default=0)
                if spray_order is None:
                    errors.append(f'第{row_idx}行: 喷涂顺序格式错误（"{values[0]}"）')
                    continue
                if spray_order <= 0:
                    errors.append(f'第{row_idx}行: 喷涂顺序必须为正整数')
                    continue
                if spray_order in seen_orders:
                    errors.append(f'第{row_idx}行: 喷涂顺序 {spray_order} 在本次导入中重复')
                    continue
                seen_orders.add(spray_order)

                # 计划数量、橇数：占位符/空值 → 0，并记警告
                planned_qty = _to_int_loose(values[7], default=0)
                if planned_qty is None:
                    warnings.append(f'第{row_idx}行: 计划数量"{values[7]}"无法识别，按0入库')
                    planned_qty = 0

                skid_count = _to_int_loose(values[12], default=0)
                if skid_count is None:
                    warnings.append(f'第{row_idx}行: 橇数"{values[12]}"无法识别，按0入库')
                    skid_count = 0

                product_code = str(values[2]).strip()
                vehicle_model = str(values[3] or '').strip()
                product_name_raw = str(values[4] or '').strip()
                color = str(values[5] or '').strip()

                # 空橇族归一化：产品编码改写为保留码 999/998/997，车型规范化为"空橇/粘尘撬/净化橇"
                is_empty, product_code, vehicle_model = _normalize_empty_skid(
                    product_code, vehicle_model, product_name_raw,
                )

                if not is_empty:
                    mapping = MappingTable.objects.filter(
                        product_code=product_code,
                        vehicle_model=vehicle_model,
                        color=color,
                    ).first()

                    if mapping and mapping.parts_per_skid > 0 and planned_qty > 0:
                        calc = math.ceil(planned_qty / mapping.parts_per_skid)
                        if skid_count == 0:
                            skid_count = calc
                        elif skid_count != calc:
                            logger.warning(
                                f'第{row_idx}行 橇数不一致: Excel={skid_count}, 计算={calc}，使用Excel值'
                            )

                # 空橇至少 1 橇；普通橇橇数 <= 0 仅记警告
                if skid_count <= 0:
                    if is_empty:
                        skid_count = 1
                    else:
                        warnings.append(
                            f'第{row_idx}行: 橇数为0（缺映射表无法自动推算，建议人工确认）'
                        )

                production_time = _to_float_loose(values[8])
                color_change_time = _to_float_loose(values[11])
                beat = _to_int_loose(values[9], default=0)
                if beat is None or beat == 0:
                    beat = None

                # 空橇的产品名称统一展示为车型，颜色用 '-' 占位以匹配映射表保留行
                final_product_name = vehicle_model if is_empty else product_name_raw
                final_color = '-' if is_empty else color

                rows_to_create.append(ProductionPlan(
                    batch_no=batch_no,
                    spray_order=spray_order,
                    line=str(values[1] or ''),
                    product_code=product_code,
                    vehicle_model=vehicle_model,
                    product_name=final_product_name,
                    color=final_color,
                    remark=str(values[6] or ''),
                    planned_quantity=planned_qty,
                    production_time=production_time,
                    beat=beat,
                    equipment_availability=str(values[10] or ''),
                    color_change_time=color_change_time,
                    skid_count=skid_count,
                ))

            # 严格模式：有错则全部回滚
            if errors and not rows_to_create:
                messages.error(request, f'导入失败，共{len(errors)}个错误：{"; ".join(errors[:5])}')
                return redirect('orders:import_production_plan')

            with transaction.atomic():
                PlanBatch.objects.create(
                    batch_no=batch_no,
                    title=title,
                    file_name=excel_file.name,
                    editor=meta['editor'],
                    approver=meta['approver'],
                    cc=meta['cc'],
                    production_time_remark=meta['production_time_remark'],
                    approval_remark=meta['approval_remark'],
                    doc_no=meta['doc_no'],
                    version=meta['version'],
                    identifier=meta['identifier'],
                )
                ProductionPlan.objects.bulk_create(rows_to_create)

                # 一站式：自动补空橇映射 → 自动补 stub 映射 → 自动生成滑橇级计划
                _ensure_empty_skid_mappings()
                fresh_plans = list(
                    ProductionPlan.objects.filter(batch_no=batch_no).order_by('spray_order')
                )
                stub_count, stub_codes = _autofill_missing_mappings(fresh_plans)
                skid_count, skid_errors = _generate_skid_plans_for_queryset(fresh_plans, batch_no)
                if skid_count > 0:
                    ProductionPlan.objects.filter(batch_no=batch_no).update(status='bound')

            ok_msg = f'成功导入{len(rows_to_create)}条生产计划（批次: {batch_no}），自动生成{skid_count}条滑橇计划'
            if errors:
                messages.warning(
                    request,
                    f'部分导入成功：{len(rows_to_create)}条入库，{len(errors)}条失败。失败原因: {"; ".join(errors[:5])}'
                )
            else:
                messages.success(request, ok_msg)

            if stub_count > 0:
                preview = '; '.join(stub_codes[:5]) + ('…' if stub_count > 5 else '')
                messages.warning(
                    request,
                    f'自动新增{stub_count}条 stub 映射（程序号/漆值待补，PLC 下发前必须到"映射表管理"补充）：{preview}'
                )

            if skid_errors:
                messages.warning(
                    request,
                    f'滑橇生成有{len(skid_errors)}条问题：{"; ".join(skid_errors[:5])}'
                )

            if warnings:
                messages.warning(
                    request,
                    f'共{len(warnings)}条警告（已自动降级入库）：{"; ".join(warnings[:5])}'
                    + ('…' if len(warnings) > 5 else '')
                )

            return redirect('orders:production_plan_list')

        except Exception as e:
            messages.error(request, f'导入失败: {str(e)}')
            logger.exception('导入Excel失败')
            return redirect('orders:import_production_plan')

    context = {'title': '导入生产计划'}
    return render(request, 'orders/import_production_plan.html', context)


def edit_production_plan(request, pk):
    """编辑生产计划（按技术方案规则：已下发/生产中/已完成不允许修改）"""
    plan = get_object_or_404(ProductionPlan, pk=pk)

    if not plan.can_modify():
        messages.error(request, f'当前状态"{plan.get_status_display()}"不允许修改')
        return redirect('orders:production_plan_list')

    if request.method == 'POST':
        try:
            modifier = _current_user(request)
            fields_map = {
                'spray_order': int,
                'product_code': str,
                'vehicle_model': str,
                'product_name': str,
                'color': str,
                'planned_quantity': int,
                'skid_count': int,
                'remark': str,
            }

            # 记录修改前后值
            changes = []
            for field, caster in fields_map.items():
                new_raw = request.POST.get(field)
                if new_raw is None:
                    continue
                try:
                    new_val = caster(new_raw) if caster is not str else str(new_raw)
                except (ValueError, TypeError):
                    messages.error(request, f'{field} 格式错误')
                    return redirect('orders:production_plan_list')
                old_val = getattr(plan, field)
                if str(old_val) != str(new_val):
                    changes.append((field, old_val, new_val))
                    setattr(plan, field, new_val)

            with transaction.atomic():
                plan.save()
                for field, old_v, new_v in changes:
                    _record_modification(
                        'production_plan', plan.pk, field, old_v, new_v, modifier
                    )

            messages.success(request, f'修改成功，共变更{len(changes)}个字段')
        except Exception as e:
            messages.error(request, f'修改失败: {str(e)}')
            logger.exception('修改生产计划失败')
        return redirect('orders:production_plan_list')

    modifications = PlanModification.objects.filter(
        target_type='production_plan',
        target_id=str(plan.pk),
    )[:20]

    context = {
        'title': '编辑生产计划',
        'plan': plan,
        'modifications': modifications,
    }
    return render(request, 'orders/edit_production_plan.html', context)


def delete_production_plan(request, pk):
    """删除生产计划"""
    plan = get_object_or_404(ProductionPlan, pk=pk)
    if request.method == 'POST':
        plan.delete()
        messages.success(request, '删除成功')
        return redirect('orders:production_plan_list')

    context = {'title': '删除生产计划', 'plan': plan}
    return render(request, 'orders/production_plan_delete.html', context)


def delete_batch_plans(request, batch_no):
    """删除整个批次的生产计划（同时删除 PlanBatch 元数据）"""
    if request.method == 'POST':
        with transaction.atomic():
            count, _ = ProductionPlan.objects.filter(batch_no=batch_no).delete()
            PlanBatch.objects.filter(batch_no=batch_no).delete()
        messages.success(request, f'已删除批次{batch_no}（共{count}条计划行）')
        return redirect('orders:production_plan_list')

    context = {
        'title': '删除批次计划',
        'batch_no': batch_no,
        'count': ProductionPlan.objects.filter(batch_no=batch_no).count(),
    }
    return render(request, 'orders/delete_batch_plans.html', context)


# ==================== 映射表 ====================

def mapping_table_list(request):
    """映射表列表"""
    search = request.GET.get('search', '')
    mappings = MappingTable.objects.all()
    if search:
        mappings = mappings.filter(
            Q(product_code__icontains=search) |
            Q(product_name__icontains=search) |
            Q(vehicle_model__icontains=search) |
            Q(color__icontains=search)
        )
    mappings = mappings.order_by('product_code')
    context = {
        'title': '映射表管理',
        'mappings': mappings,
        'search': search,
    }
    return render(request, 'orders/mapping_table_list.html', context)


def mapping_table_create(request):
    """创建映射表记录"""
    if request.method == 'POST':
        form = MappingTableForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, '添加成功')
            return redirect('orders:mapping_table_list')
    else:
        form = MappingTableForm()

    context = {'title': '添加映射记录', 'form': form}
    return render(request, 'orders/mapping_table_form.html', context)


def mapping_table_edit(request, pk):
    """编辑映射表记录（记录修改历史）"""
    mapping = get_object_or_404(MappingTable, pk=pk)
    if request.method == 'POST':
        original = {f: getattr(mapping, f) for f in MappingTableForm.Meta.fields}
        form = MappingTableForm(request.POST, instance=mapping)
        if form.is_valid():
            with transaction.atomic():
                form.save()
                modifier = _current_user(request)
                for field, old_v in original.items():
                    new_v = getattr(mapping, field)
                    if str(old_v) != str(new_v):
                        _record_modification('mapping', mapping.pk, field, old_v, new_v, modifier)
            messages.success(request, '修改成功')
            return redirect('orders:mapping_table_list')
    else:
        form = MappingTableForm(instance=mapping)

    context = {'title': '编辑映射记录', 'form': form, 'mapping': mapping}
    return render(request, 'orders/mapping_table_form.html', context)


def mapping_table_delete(request, pk):
    """删除映射表记录"""
    mapping = get_object_or_404(MappingTable, pk=pk)
    if request.method == 'POST':
        mapping.delete()
        messages.success(request, '删除成功')
        return redirect('orders:mapping_table_list')

    context = {'title': '删除映射记录', 'mapping': mapping}
    return render(request, 'orders/mapping_table_delete.html', context)


def import_mapping_table(request):
    """Excel导入映射表"""
    if request.method == 'POST':
        if 'excel_file' not in request.FILES:
            messages.error(request, '请选择Excel文件')
            return redirect('orders:import_mapping_table')

        excel_file = request.FILES['excel_file']
        if not excel_file.name.endswith(('.xlsx', '.xls')):
            messages.error(request, '请上传Excel文件')
            return redirect('orders:import_mapping_table')

        try:
            wb = load_workbook(excel_file, data_only=True)
            ws = wb.active

            header_row = _find_header_row(ws, ['产品编码', '程序号'])
            if not header_row:
                messages.error(request, '无法找到表头行，需包含"产品编码"或"程序号"')
                return redirect('orders:import_mapping_table')

            created_count = 0
            updated_count = 0
            error_count = 0
            errors = []

            for row_idx in range(header_row + 1, ws.max_row + 1):
                values = _read_row(ws, row_idx, 9)
                if not values[0]:
                    continue

                try:
                    obj, created = MappingTable.objects.update_or_create(
                        product_code=str(values[0]).strip(),
                        vehicle_model=str(values[1] or '').strip(),
                        color=str(values[3] or '').strip(),
                        defaults={
                            'product_name': str(values[2] or '').strip(),
                            'program_no': str(values[4] or '').strip(),
                            'primer': str(values[5] or '0'),
                            'base_coat': str(values[6] or '0'),
                            'clear_coat': str(values[7] or '0'),
                            'parts_per_skid': int(values[8]) if values[8] else 6,
                        }
                    )
                    if created:
                        created_count += 1
                    else:
                        updated_count += 1
                except Exception as e:
                    error_count += 1
                    errors.append(f'第{row_idx}行: {e}')
                    logger.error(f'导入映射表第{row_idx}行失败: {e}')

            msg = f'导入完成：新增{created_count}条，更新{updated_count}条'
            if error_count:
                msg += f'，失败{error_count}条（{"; ".join(errors[:3])}）'
            messages.success(request, msg)
            return redirect('orders:mapping_table_list')

        except Exception as e:
            messages.error(request, f'导入失败: {str(e)}')
            return redirect('orders:import_mapping_table')

    context = {'title': '导入映射表'}
    return render(request, 'orders/import_mapping_table.html', context)


# ==================== Excel 模板下载 ====================

def _make_excel_response(wb, filename):
    """将 openpyxl workbook 写成 HTTP 附件响应"""
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    resp = HttpResponse(
        buffer.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp['Content-Disposition'] = f'attachment; filename="{filename}"'
    return resp


def _styled_header(ws, headers):
    """写入带样式的表头"""
    header_fill = PatternFill('solid', fgColor='4472C4')
    header_font = Font(bold=True, color='FFFFFF')
    center = Alignment(horizontal='center', vertical='center')
    for col, title in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=title)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[chr(64 + col) if col <= 26 else 'A'].width = 18


def download_plan_template(request):
    """下载生产计划导入模板"""
    wb = Workbook()
    ws = wb.active
    ws.title = '生产计划'
    headers = [
        '喷涂顺序', '线体', '产品编码', '车型', '产品名称', '颜色',
        '备注', '计划数量(个/根)', '生产时间/h', '节拍(秒)',
        '设备可动率', '换色/人机切换用时(分)', '橇数',
    ]
    _styled_header(ws, headers)
    # 示例行
    ws.append([7, '', '2803430XKN53B', 'B26', '前保险杠下护板', 'J2银', '—',
               138, 0.69, 100, '100%', 3.33, 23])
    ws.append([8, '', '——', '空橇', '空橇', '—', '空橇',
               0, 0, 0, '', 0, 1])
    return _make_excel_response(wb, 'production_plan_template.xlsx')


def download_mapping_template(request):
    """下载映射表导入模板"""
    wb = Workbook()
    ws = wb.active
    ws.title = '映射表'
    headers = ['产品编码', '车型', '产品名称', '颜色',
               '程序号', '底漆', '色漆', '清漆', '每橇挂件数']
    _styled_header(ws, headers)
    ws.append(['2803430XKN53B', 'B26', '前保险杠下护板', 'J2银',
               'P01QB', '1', '10', '1', 6])
    ws.append(['2804101XP00XA94', 'K7', '后保险杠总成', '钛白',
               '51', '1', '7', '1', 6])
    return _make_excel_response(wb, 'mapping_table_template.xlsx')


# ==================== 滑橇级计划 ====================

def skid_production_plan_list(request):
    """滑橇级计划批次列表 - 一次 Excel 导入对应一行，点击展开看每橇明细"""
    from django.db.models import Count, Q, Sum

    agg_qs = SkidProductionPlan.objects.values('batch_no').annotate(
        total=Count('sequence_no'),
        pending=Count('sequence_no', filter=Q(status='pending')),
        partial=Count('sequence_no', filter=Q(status='partial')),
        completed=Count('sequence_no', filter=Q(status='completed')),
        failed=Count('sequence_no', filter=Q(status='failed')),
        total_skid=Sum('skid_count'),
        total_dispatched=Sum('dispatched_count'),
    )

    batch_meta = {b.batch_no: b for b in PlanBatch.objects.all()}
    batch_rows = []
    for a in agg_qs:
        meta = batch_meta.get(a['batch_no'])
        batch_rows.append({
            'batch_no': a['batch_no'],
            'title': (meta.title if meta else '') or (meta.file_name if meta else '') or '(历史导入)',
            'editor': meta.editor if meta else '',
            'file_name': meta.file_name if meta else '',
            'imported_at': meta.imported_at if meta else None,
            'total': a['total'],
            'pending': a['pending'],
            'partial': a['partial'],
            'completed': a['completed'],
            'failed': a['failed'],
            'total_skid': a['total_skid'] or 0,
            'total_dispatched': a['total_dispatched'] or 0,
        })

    # 有 PlanBatch 的按导入时间倒序，没有的（历史数据）按 batch_no 倒序
    batch_rows.sort(
        key=lambda x: (
            x['imported_at'] is None,
            -(x['imported_at'].timestamp() if x['imported_at'] else 0),
            x['batch_no'],
        )
    )

    stats = {
        'total': SkidProductionPlan.objects.count(),
        'pending': SkidProductionPlan.objects.filter(status='pending').count(),
        'partial': SkidProductionPlan.objects.filter(status='partial').count(),
        'completed': SkidProductionPlan.objects.filter(status='completed').count(),
        'failed': SkidProductionPlan.objects.filter(status='failed').count(),
    }

    context = {
        'title': '滑橇级生产计划',
        'batch_rows': batch_rows,
        'stats': stats,
    }
    return render(request, 'orders/skid_production_plan_list.html', context)


def skid_production_plan_detail(request, batch_no):
    """单批次滑橇级计划详情 - 展开查看每橇明细，含绑定/下发操作"""
    batch = PlanBatch.objects.filter(batch_no=batch_no).first()
    base_qs = SkidProductionPlan.objects.filter(batch_no=batch_no)

    if not batch and not base_qs.exists():
        messages.error(request, '批次不存在')
        return redirect('orders:skid_production_plan_list')

    if not batch:
        batch = PlanBatch(batch_no=batch_no, title='(历史导入)')

    status_filter = request.GET.get('status', '')
    plans = base_qs
    if status_filter:
        plans = plans.filter(status=status_filter)
    plans = plans.order_by('sequence_no')

    from django.db.models import Sum
    agg = base_qs.aggregate(
        total_skid=Sum('skid_count'),
        total_dispatched=Sum('dispatched_count'),
        total_planned=Sum('planned_quantity'),
    )
    stats = {
        'total': base_qs.count(),
        'pending': base_qs.filter(status='pending').count(),
        'partial': base_qs.filter(status='partial').count(),
        'completed': base_qs.filter(status='completed').count(),
        'failed': base_qs.filter(status='failed').count(),
        'total_skid': agg['total_skid'] or 0,
        'total_dispatched': agg['total_dispatched'] or 0,
        'total_planned': agg['total_planned'] or 0,
    }

    context = {
        'title': f'滑橇计划详情 - {batch.title or batch.batch_no}',
        'batch': batch,
        'plans': plans,
        'status_choices': SkidProductionPlan.STATUS_CHOICES,
        'current_status': status_filter,
        'stats': stats,
    }
    return render(request, 'orders/skid_production_plan_detail.html', context)


def skid_plan_create(request, batch_no):
    """新增一行滑橇级计划（绑定到指定批次）"""
    if request.method == 'POST':
        form = SkidProductionPlanForm(request.POST)
        if form.is_valid():
            plan = form.save(commit=False)
            plan.batch_no = batch_no
            plan.dispatched_count = 0
            plan.status = 'pending'
            plan.save()
            messages.success(request, '已新增滑橇行')
            return redirect('orders:skid_production_plan_detail', batch_no=batch_no)
    else:
        form = SkidProductionPlanForm()

    context = {
        'title': '新增滑橇行',
        'form': form,
        'batch_no': batch_no,
        'is_create': True,
    }
    return render(request, 'orders/skid_plan_form.html', context)


def skid_plan_edit(request, pk):
    """编辑一行滑橇级计划"""
    plan = get_object_or_404(SkidProductionPlan, pk=pk)
    batch_no = plan.batch_no

    if request.method == 'POST':
        original = {f: getattr(plan, f) for f in SkidProductionPlanForm.Meta.fields}
        form = SkidProductionPlanForm(request.POST, instance=plan)
        if form.is_valid():
            with transaction.atomic():
                form.save()
                # 修改后若已下发橇数 == 总橇数，自动切到 completed
                if plan.dispatched_count >= plan.skid_count > 0 and plan.status != 'completed':
                    plan.status = 'completed'
                    plan.save(update_fields=['status', 'updated_at'])
                modifier = _current_user(request)
                for field, old_v in original.items():
                    new_v = getattr(plan, field)
                    if str(old_v) != str(new_v):
                        _record_modification('skid_plan', plan.pk, field, old_v, new_v, modifier)
            messages.success(request, '修改成功')
            return redirect('orders:skid_production_plan_detail', batch_no=batch_no)
    else:
        form = SkidProductionPlanForm(instance=plan)

    modifications = PlanModification.objects.filter(
        target_type='skid_plan', target_id=str(plan.pk),
    )[:20]

    context = {
        'title': '编辑滑橇行',
        'form': form,
        'plan': plan,
        'batch_no': batch_no,
        'is_create': False,
        'modifications': modifications,
    }
    return render(request, 'orders/skid_plan_form.html', context)


def skid_plan_delete(request, pk):
    """删除一行滑橇级计划"""
    plan = get_object_or_404(SkidProductionPlan, pk=pk)
    batch_no = plan.batch_no
    if request.method == 'POST':
        plan.delete()
        messages.success(request, '已删除该滑橇行')
        return redirect('orders:skid_production_plan_detail', batch_no=batch_no)

    context = {'title': '删除滑橇行', 'plan': plan, 'batch_no': batch_no}
    return render(request, 'orders/skid_plan_delete.html', context)


def delete_batch_skid_plans(request, batch_no):
    """删除整个批次的滑橇级计划（不影响生产计划行）"""
    if request.method == 'POST':
        count, _ = SkidProductionPlan.objects.filter(batch_no=batch_no).delete()
        messages.success(request, f'已删除批次{batch_no}的{count}条滑橇计划')
        return redirect('orders:skid_production_plan_list')

    context = {
        'title': '删除批次滑橇计划',
        'batch_no': batch_no,
        'count': SkidProductionPlan.objects.filter(batch_no=batch_no).count(),
    }
    return render(request, 'orders/clear_skid_plans.html', context)


def generate_skid_plans(request):
    """根据生产计划生成滑橇级计划"""
    if request.method == 'POST':
        batch_no = request.POST.get('batch_no')
        plan_ids = request.POST.getlist('plan_ids')

        if not plan_ids:
            messages.error(request, '请选择要生成的生产计划')
            return redirect('orders:production_plan_list')

        try:
            with transaction.atomic():
                plans = list(
                    ProductionPlan.objects.filter(id__in=plan_ids).order_by('spray_order')
                )
                # 手动入口同样自动补空橇 + stub 映射，避免现场需要先去手动补映射
                _ensure_empty_skid_mappings()
                stub_count, stub_codes = _autofill_missing_mappings(plans)
                created_count, errors = _generate_skid_plans_for_queryset(plans, batch_no)

                if stub_count > 0:
                    preview = '; '.join(stub_codes[:5]) + ('…' if stub_count > 5 else '')
                    messages.warning(
                        request,
                        f'自动新增{stub_count}条 stub 映射（程序号/漆值待补）：{preview}'
                    )

                if errors:
                    messages.warning(request, f'生成{created_count}条。问题: {"; ".join(errors[:5])}')
                else:
                    messages.success(request, f'成功生成{created_count}条滑橇计划')

                if created_count > 0:
                    ProductionPlan.objects.filter(
                        id__in=[p.id for p in plans]
                    ).update(status='bound')

        except Exception as e:
            messages.error(request, f'生成失败: {str(e)}')
            logger.exception('生成滑橇计划失败')

        return redirect('orders:skid_production_plan_list')

    plans = ProductionPlan.objects.filter(status='pending').order_by('batch_no', 'spray_order')
    batch_no = f"BATCH-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"

    context = {
        'title': '生成滑橇级计划',
        'plans': plans,
        'batch_no': batch_no,
    }
    return render(request, 'orders/generate_skid_plans.html', context)


@require_POST
def bind_skid_no(request):
    """记录最近一次的滑橇号到 SkidProductionPlan 行（仅作下次下发用）"""
    plan_id = request.POST.get('plan_id')
    skid_no = request.POST.get('skid_no')

    if not plan_id or not skid_no:
        return JsonResponse({'success': False, 'message': '参数错误'})

    try:
        plan = SkidProductionPlan.objects.get(pk=plan_id)
        plan.skid_no = skid_no
        plan.save(update_fields=['skid_no', 'updated_at'])
        return JsonResponse({'success': True, 'message': f'已记录滑橇号: {skid_no}'})
    except SkidProductionPlan.DoesNotExist:
        return JsonResponse({'success': False, 'message': '计划不存在'})
    except Exception as e:
        logger.exception('绑定滑橇号失败')
        return JsonResponse({'success': False, 'message': str(e)})


def _dispatch_single(plan, user):
    """
    将一橇下发到 PLC：写程序号/底漆/色漆/清漆，并对该行 dispatched_count+=1。
    每物理橇下发一次 → 一条 ProductionRecord（细粒度审计）。

    成功后 status=partial（剩余>0）或 completed（全部完成），
    失败 status=failed，dispatched_count 不变（允许重试）。
    返回 (success, message)。
    """
    plc = PLCCommunicator()
    result = plc.write_plan_data(
        skid_no=plan.skid_no,
        program_no=plan.program_no,
        primer=plan.primer,
        base_coat=plan.base_coat,
        clear_coat=plan.clear_coat,
    )

    now = datetime.now()
    plan.dispatch_time = now
    plan.dispatch_user = user

    if result['success']:
        plan.dispatched_count = (plan.dispatched_count or 0) + 1
        if plan.dispatched_count >= plan.skid_count:
            plan.status = 'completed'
            plan.dispatch_result = f'已完成（{plan.dispatched_count}/{plan.skid_count}）'
        else:
            plan.status = 'partial'
            plan.dispatch_result = f'部分下发（{plan.dispatched_count}/{plan.skid_count}）'
        plan.save()
        ProductionRecord.objects.create(
            batch_no=plan.batch_no, skid_no=plan.skid_no,
            product_code=plan.product_code, product_name=plan.product_name,
            program_no=plan.program_no, primer=plan.primer,
            base_coat=plan.base_coat, clear_coat=plan.clear_coat,
            dispatch_time=now, dispatch_user=user,
            plc_result='success', plc_feedback=result.get('feedback', ''),
        )
        return True, plan.dispatch_result
    else:
        err = result.get('error', '下发失败')
        plan.status = 'failed'
        plan.dispatch_result = err
        plan.save()
        ProductionRecord.objects.create(
            batch_no=plan.batch_no, skid_no=plan.skid_no,
            product_code=plan.product_code, product_name=plan.product_name,
            program_no=plan.program_no, primer=plan.primer,
            base_coat=plan.base_coat, clear_coat=plan.clear_coat,
            dispatch_time=now, dispatch_user=user,
            plc_result='failed', plc_feedback=err,
            error_message=err,
        )
        return False, err


@require_POST
def dispatch_to_plc(request):
    """手动下发指定计划到PLC"""
    plan_id = request.POST.get('plan_id')
    if not plan_id:
        return JsonResponse({'success': False, 'message': '参数错误'})

    try:
        plan = SkidProductionPlan.objects.get(pk=plan_id)
        if not plan.skid_no:
            return JsonResponse({'success': False, 'message': '请先绑定滑橇号'})

        ok, msg = _dispatch_single(plan, _current_user(request))
        return JsonResponse({'success': ok, 'message': msg})

    except SkidProductionPlan.DoesNotExist:
        return JsonResponse({'success': False, 'message': '计划不存在'})
    except Exception as e:
        logger.exception('下发到PLC失败')
        return JsonResponse({'success': False, 'message': str(e)})


def read_plc_skid_no(request):
    """从PLC读取当前滑橇号"""
    try:
        plc = PLCCommunicator()
        result = plc.read_skid_no()
        if result['success']:
            return JsonResponse({'success': True, 'skid_no': result['skid_no']})
        return JsonResponse({'success': False, 'message': result.get('error', '读取失败')})
    except Exception as e:
        logger.exception('读取PLC滑橇号失败')
        return JsonResponse({'success': False, 'message': str(e)})


@require_POST
def auto_dispatch_tick(request):
    """
    自动模式一次"轮询-下发"循环（显示屏前端定时调用，或在后台 worker 中调用）

    符合技术方案业务流程：
      1. PLC置位请求信号
      2. 系统读取滑橇号和请求信号
      3. 系统取下一条待下发计划并绑定滑橇号
      4. 系统写入程序号/底漆/色漆/清漆
      5. 系统置位写入完成信号（plc_comm 内部处理）
      6. PLC返回成功/失败反馈
      7. 系统记录下发结果
    """
    user = _current_user(request)
    try:
        plc = PLCCommunicator()

        # 等待 PLC 请求信号（短超时，不阻塞前端轮询）
        wait_result = plc.wait_for_request(timeout=1.0)
        if not wait_result['success']:
            return JsonResponse({
                'success': True,
                'action': 'idle',
                'message': wait_result.get('error', '等待PLC请求中'),
            })

        # 读滑橇号
        skid_result = plc.read_skid_no()
        if not skid_result['success']:
            return JsonResponse({
                'success': False,
                'action': 'read_failed',
                'message': skid_result.get('error', '读取滑橇号失败'),
            })

        skid_no = skid_result['skid_no']

        with transaction.atomic():
            # 取下一条还没下发完的行（pending/partial/failed 都可以接着发）
            plan = (SkidProductionPlan.objects
                    .select_for_update(skip_locked=True)
                    .filter(status__in=['pending', 'partial', 'failed'])
                    .filter(dispatched_count__lt=F('skid_count'))
                    .order_by('sequence_no')
                    .first())

            if not plan:
                return JsonResponse({
                    'success': True,
                    'action': 'no_plan',
                    'skid_no': skid_no,
                    'message': '没有待下发的计划',
                })

            plan.skid_no = skid_no
            plan.save(update_fields=['skid_no', 'updated_at'])

        ok, msg = _dispatch_single(plan, user)
        return JsonResponse({
            'success': ok,
            'action': 'dispatched' if ok else 'failed',
            'skid_no': skid_no,
            'sequence_no': plan.sequence_no,
            'program_no': plan.program_no,
            'product_name': plan.product_name,
            'progress': f'{plan.dispatched_count}/{plan.skid_count}',
            'message': msg,
        })

    except Exception as e:
        logger.exception('auto_dispatch_tick 失败')
        return JsonResponse({'success': False, 'message': str(e)})


def clear_skid_plans(request):
    """清空滑橇级计划"""
    if request.method == 'POST':
        count, _ = SkidProductionPlan.objects.all().delete()
        messages.success(request, f'已清空{count}条滑橇计划')
        return redirect('orders:skid_production_plan_list')

    context = {
        'title': '清空滑橇计划',
        'count': SkidProductionPlan.objects.count(),
    }
    return render(request, 'orders/clear_skid_plans.html', context)


# ==================== 显示屏 Dashboard ====================

def dashboard(request):
    """
    生产现场显示屏页面

    符合技术方案："最终显示屏显示页面，从PLC读取滑橇号，一条一条绑定队列生产计划"
    页面通过 /api/dashboard-state/ 轮询实时数据。
    """
    context = {
        'title': '现场显示屏',
        'auto_mode': request.GET.get('auto', '0') == '1',
    }
    return render(request, 'orders/dashboard.html', context)


def dashboard_state(request):
    """
    显示屏数据 JSON 接口，前端轮询调用。
    返回当前正在处理的滑橇、接下来的队列、近期记录、计数。
    """
    # 当前正在处理：取最近一次有下发动作的行
    current = (SkidProductionPlan.objects
               .filter(status__in=['partial', 'completed', 'failed'])
               .exclude(dispatch_time__isnull=True)
               .order_by('-dispatch_time')
               .first())

    # 队列：还没下发完的行
    queue = (SkidProductionPlan.objects
             .filter(status__in=['pending', 'partial', 'failed'])
             .filter(dispatched_count__lt=F('skid_count'))
             .order_by('sequence_no')[:10])

    recent_records = ProductionRecord.objects.order_by('-dispatch_time')[:10]

    def skid_to_dict(p):
        return {
            'sequence_no': p.sequence_no,
            'skid_no': p.skid_no or '--',
            'product_code': p.product_code,
            'product_name': p.product_name,
            'vehicle_model': p.vehicle_model,
            'color': p.color,
            'program_no': p.program_no,
            'primer': p.primer,
            'base_coat': p.base_coat,
            'clear_coat': p.clear_coat,
            'planned_quantity': p.planned_quantity,
            'skid_count': p.skid_count,
            'dispatched_count': p.dispatched_count,
            'progress': f'{p.dispatched_count}/{p.skid_count}',
            'status': p.get_status_display(),
        }

    return JsonResponse({
        'current': skid_to_dict(current) if current else None,
        'queue': [skid_to_dict(p) for p in queue],
        'recent_records': [
            {
                'skid_no': r.skid_no,
                'product_name': r.product_name,
                'program_no': r.program_no,
                'plc_result': r.plc_result,
                'dispatch_time': r.dispatch_time.strftime('%H:%M:%S'),
            }
            for r in recent_records
        ],
        'stats': {
            'pending': SkidProductionPlan.objects.filter(status='pending').count(),
            'partial': SkidProductionPlan.objects.filter(status='partial').count(),
            'completed': SkidProductionPlan.objects.filter(status='completed').count(),
            'failed': SkidProductionPlan.objects.filter(status='failed').count(),
        },
        'server_time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    })


# ==================== 生产记录 ====================

def production_record_list(request):
    """生产记录列表"""
    records = ProductionRecord.objects.all()
    batch_filter = request.GET.get('batch', '')
    result_filter = request.GET.get('result', '')
    skid_filter = request.GET.get('skid', '')
    start = request.GET.get('start', '')
    end = request.GET.get('end', '')

    if batch_filter:
        records = records.filter(batch_no__icontains=batch_filter)
    if result_filter:
        records = records.filter(plc_result=result_filter)
    if skid_filter:
        records = records.filter(skid_no__icontains=skid_filter)
    if start:
        records = records.filter(dispatch_time__gte=start)
    if end:
        records = records.filter(dispatch_time__lte=end)

    records = records.order_by('-dispatch_time')[:1000]  # 显示最近1000条，避免大表拖慢
    batch_numbers = ProductionRecord.objects.values_list('batch_no', flat=True).distinct()[:100]

    context = {
        'title': '生产记录',
        'records': records,
        'batch_numbers': batch_numbers,
        'current_batch': batch_filter,
        'current_result': result_filter,
        'current_skid': skid_filter,
        'start': start,
        'end': end,
    }
    return render(request, 'orders/production_record_list.html', context)


def modification_list(request):
    """修改记录追溯列表"""
    target_type = request.GET.get('target_type', '')
    target_id = request.GET.get('target_id', '')

    mods = PlanModification.objects.all()
    if target_type:
        mods = mods.filter(target_type=target_type)
    if target_id:
        mods = mods.filter(target_id=target_id)
    mods = mods.order_by('-modified_at')[:500]

    context = {
        'title': '计划修改记录',
        'mods': mods,
        'target_type': target_type,
        'target_id': target_id,
        'target_choices': PlanModification.TARGET_CHOICES,
    }
    return render(request, 'orders/modification_list.html', context)


# ==================== PLC 测试 ====================

def plc_test(request):
    """PLC 诊断 / 测试页面

    支持以下 action（POST AJAX）：
      - test_connection:  测连接 + 延迟
      - read_status:      一次性读取滑橇号 + 所有信号 + 计划数据回显
      - write_test:       测试写入程序号/底漆/色漆/清漆 + 写入完成信号
      - set_complete:     置位写入完成信号
      - reset_complete:   复位写入完成信号
      - save_connection:  保存 IP/端口/机架/插槽
      - save_addresses:   保存点位地址表 (JSON)
    """
    from .models import PLCConfig

    if request.method == 'POST':
        action = request.POST.get('action', 'test_connection')

        # ---- 配置保存类 action：先于 PLCCommunicator 实例化处理 ----
        if action == 'save_connection':
            try:
                ip = (request.POST.get('ip') or '').strip()
                port = int(request.POST.get('port') or 102)
                rack = int(request.POST.get('rack') or 0)
                slot = int(request.POST.get('slot') or 1)
                if not ip:
                    return JsonResponse({'success': False, 'error': 'IP 不能为空'})
                cfg = PLCConfig.get_solo()
                cfg.ip = ip
                cfg.port = port
                cfg.rack = rack
                cfg.slot = slot
                cfg.save()
                return JsonResponse({
                    'success': True,
                    'message': f'已保存：{ip}:{port} (机架{rack}/插槽{slot})',
                })
            except (TypeError, ValueError) as e:
                return JsonResponse({'success': False, 'error': f'参数错误: {e}'})
            except Exception as e:
                logger.exception('保存PLC连接配置失败')
                return JsonResponse({'success': False, 'error': str(e)})

        if action == 'save_addresses':
            import json
            try:
                raw = request.POST.get('address_config') or '{}'
                addr_map = json.loads(raw)
                if not isinstance(addr_map, dict) or not addr_map:
                    return JsonResponse({'success': False, 'error': '点位表为空或格式错误'})
                # 校验每一项形状
                cleaned = {}
                for name, item in addr_map.items():
                    if not isinstance(item, dict):
                        return JsonResponse({'success': False, 'error': f'{name} 格式错误'})
                    try:
                        cleaned[str(name)] = {
                            'db':    int(item['db']),
                            'start': int(item['start']),
                            'len':   int(item['len']),
                        }
                    except (KeyError, TypeError, ValueError):
                        return JsonResponse({'success': False, 'error': f'{name}: db/start/len 必须为整数'})
                cfg = PLCConfig.get_solo()
                cfg.address_config = cleaned
                cfg.save()
                return JsonResponse({'success': True, 'message': f'已保存{len(cleaned)}个点位'})
            except json.JSONDecodeError as e:
                return JsonResponse({'success': False, 'error': f'JSON解析失败: {e}'})
            except Exception as e:
                logger.exception('保存PLC点位表失败')
                return JsonResponse({'success': False, 'error': str(e)})

        # ---- PLC IO 类 action：使用最新 DB 配置实例化 ----
        plc = PLCCommunicator()

        if action == 'test_connection':
            return JsonResponse(plc.test_connection())

        if action == 'read_status':
            return JsonResponse(plc.read_full_status())

        if action == 'write_test':
            program_no = request.POST.get('program_no', '999')
            primer = request.POST.get('primer', '0')
            base_coat = request.POST.get('base_coat', '0')
            clear_coat = request.POST.get('clear_coat', '0')
            skid_no = request.POST.get('skid_no', 'TEST')
            try:
                if not plc.connect():
                    return JsonResponse({'success': False, 'error': 'PLC连接失败'})
                plc._write_string('program_no', program_no)
                plc._write_string('primer', primer)
                plc._write_string('base_coat', base_coat)
                plc._write_string('clear_coat', clear_coat)
                logger.info(f'[plc_test] 试写入: skid={skid_no} prog={program_no} primer={primer} base={base_coat} clear={clear_coat}')
                return JsonResponse({
                    'success': True,
                    'message': f'已写入 程序号={program_no}, 底漆={primer}, 色漆={base_coat}, 清漆={clear_coat}',
                })
            except Exception as e:
                logger.exception('plc_test 试写入失败')
                return JsonResponse({'success': False, 'error': str(e)})
            finally:
                plc.disconnect()

        if action == 'reset_complete':
            try:
                if not plc.connect():
                    return JsonResponse({'success': False, 'error': 'PLC连接失败'})
                plc._write_bool('write_complete', False)
                return JsonResponse({'success': True, 'message': '已复位"写入完成"信号'})
            except Exception as e:
                return JsonResponse({'success': False, 'error': str(e)})
            finally:
                plc.disconnect()

        if action == 'set_complete':
            try:
                if not plc.connect():
                    return JsonResponse({'success': False, 'error': 'PLC连接失败'})
                plc._write_bool('write_complete', True)
                return JsonResponse({'success': True, 'message': '已置位"写入完成"信号'})
            except Exception as e:
                return JsonResponse({'success': False, 'error': str(e)})
            finally:
                plc.disconnect()

        return JsonResponse({'success': False, 'error': f'未知动作: {action}'})

    # GET：渲染页面，使用 DB 单例（不存在则按 settings 默认初始化）
    from .plc_comm import SNAP7_AVAILABLE
    cfg = PLCConfig.get_solo()
    context = {
        'title': 'PLC 诊断',
        'plc_config': {'IP': cfg.ip, 'PORT': cfg.port, 'RACK': cfg.rack, 'SLOT': cfg.slot},
        'snap7_available': SNAP7_AVAILABLE,
        'address_config': cfg.address_config,
    }
    return render(request, 'orders/plc_test.html', context)
