"""
上位机通信接口 (HTTP JSON API)

技术方案要求：
  预留上位机通信接口，方便后续与其他系统或上位机软件对接。
  可预留：计划查询、计划下发、生产记录查询、PLC状态查询。

接口说明：
  所有接口返回统一 JSON 格式：{"code": 0, "msg": "...", "data": {...}}
    code = 0 表示成功，非 0 表示错误。

  GET  /api/plans/              查询生产计划（参数：batch, status, page, page_size）
  GET  /api/skid-plans/         查询滑橇级计划（参数：batch, status, skid_no, page, page_size）
  GET  /api/records/            查询生产记录（参数：batch, skid_no, result, start, end, page, page_size）
  POST /api/skid-plans/<id>/dispatch/   下发指定滑橇计划到PLC
  GET  /api/plc/status/         查询PLC连接状态
  POST /api/plc/tick/           触发一次"读PLC->绑定->下发"循环（供上位机/看板定时调用）

后期接入第三方上位机时：
  - 若改为网口/TCP 通信，在 plc_comm 中维护，本层保持不变。
  - 可按需增加鉴权（API-Key / Token），现阶段以稳定落地为主。
"""
import json
from datetime import datetime

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from django.core.paginator import Paginator

from .models import ProductionPlan, SkidProductionPlan, ProductionRecord
from .plc_comm import PLCCommunicator
from .views import _dispatch_single, _current_user


def _ok(data=None, msg='ok'):
    return JsonResponse({'code': 0, 'msg': msg, 'data': data or {}})


def _err(msg, code=1, data=None):
    return JsonResponse({'code': code, 'msg': msg, 'data': data or {}})


def _paginate(request, queryset, default_size=50, max_size=500):
    try:
        page = int(request.GET.get('page', 1))
        size = min(int(request.GET.get('page_size', default_size)), max_size)
    except ValueError:
        page, size = 1, default_size
    paginator = Paginator(queryset, size)
    page_obj = paginator.get_page(page)
    return page_obj, {
        'page': page_obj.number,
        'page_size': size,
        'total': paginator.count,
        'total_pages': paginator.num_pages,
    }


def _plan_to_dict(p):
    return {
        'id': p.pk,
        'batch_no': p.batch_no,
        'spray_order': p.spray_order,
        'product_code': p.product_code,
        'vehicle_model': p.vehicle_model,
        'product_name': p.product_name,
        'color': p.color,
        'planned_quantity': p.planned_quantity,
        'skid_count': p.skid_count,
        'status': p.status,
        'status_label': p.get_status_display(),
        'created_at': p.created_at.strftime('%Y-%m-%d %H:%M:%S'),
    }


def _skid_to_dict(p):
    return {
        'sequence_no': p.sequence_no,
        'batch_no': p.batch_no,
        'skid_no': p.skid_no,
        'source_spray_order': p.source_spray_order,
        'product_code': p.product_code,
        'vehicle_model': p.vehicle_model,
        'product_name': p.product_name,
        'color': p.color,
        'planned_quantity': p.planned_quantity,
        'skid_count': p.skid_count,
        'parts_per_skid': p.parts_per_skid,
        'dispatched_count': p.dispatched_count,
        'program_no': p.program_no,
        'primer': p.primer,
        'base_coat': p.base_coat,
        'clear_coat': p.clear_coat,
        'status': p.status,
        'status_label': p.get_status_display(),
        'dispatch_time': p.dispatch_time.strftime('%Y-%m-%d %H:%M:%S') if p.dispatch_time else None,
        'dispatch_result': p.dispatch_result,
    }


def _record_to_dict(r):
    return {
        'id': r.pk,
        'batch_no': r.batch_no,
        'skid_no': r.skid_no,
        'product_code': r.product_code,
        'product_name': r.product_name,
        'program_no': r.program_no,
        'primer': r.primer,
        'base_coat': r.base_coat,
        'clear_coat': r.clear_coat,
        'dispatch_time': r.dispatch_time.strftime('%Y-%m-%d %H:%M:%S'),
        'dispatch_user': r.dispatch_user,
        'plc_result': r.plc_result,
        'plc_feedback': r.plc_feedback,
        'error_message': r.error_message,
    }


# ==================== 计划查询 ====================

@require_GET
def api_plans(request):
    """查询生产计划"""
    qs = ProductionPlan.objects.all()
    batch = request.GET.get('batch')
    status = request.GET.get('status')
    if batch:
        qs = qs.filter(batch_no=batch)
    if status:
        qs = qs.filter(status=status)
    qs = qs.order_by('batch_no', 'spray_order')

    page_obj, meta = _paginate(request, qs)
    return _ok({
        'items': [_plan_to_dict(p) for p in page_obj.object_list],
        'pagination': meta,
    })


@require_GET
def api_skid_plans(request):
    """查询滑橇级计划"""
    qs = SkidProductionPlan.objects.all()
    batch = request.GET.get('batch')
    status = request.GET.get('status')
    skid_no = request.GET.get('skid_no')
    if batch:
        qs = qs.filter(batch_no=batch)
    if status:
        qs = qs.filter(status=status)
    if skid_no:
        qs = qs.filter(skid_no=skid_no)
    qs = qs.order_by('sequence_no')

    page_obj, meta = _paginate(request, qs)
    return _ok({
        'items': [_skid_to_dict(p) for p in page_obj.object_list],
        'pagination': meta,
    })


@require_GET
def api_records(request):
    """查询生产记录"""
    qs = ProductionRecord.objects.all()
    batch = request.GET.get('batch')
    skid_no = request.GET.get('skid_no')
    result = request.GET.get('result')
    start = request.GET.get('start')
    end = request.GET.get('end')

    if batch:
        qs = qs.filter(batch_no=batch)
    if skid_no:
        qs = qs.filter(skid_no=skid_no)
    if result:
        qs = qs.filter(plc_result=result)
    if start:
        qs = qs.filter(dispatch_time__gte=start)
    if end:
        qs = qs.filter(dispatch_time__lte=end)
    qs = qs.order_by('-dispatch_time')

    page_obj, meta = _paginate(request, qs)
    return _ok({
        'items': [_record_to_dict(r) for r in page_obj.object_list],
        'pagination': meta,
    })


# ==================== 计划下发 ====================

@csrf_exempt
@require_POST
def api_dispatch_skid(request, pk):
    """下发指定滑橇计划到 PLC

    调用方可在请求体携带 JSON：{"skid_no": "..."} 用于补充绑定滑橇号。
    """
    try:
        plan = SkidProductionPlan.objects.get(pk=pk)
    except SkidProductionPlan.DoesNotExist:
        return _err('计划不存在', code=404)

    try:
        body = json.loads(request.body.decode('utf-8')) if request.body else {}
    except Exception:
        body = {}

    skid_no = body.get('skid_no') or plan.skid_no
    if not skid_no:
        return _err('缺少滑橇号，请先绑定')

    if plan.skid_no != skid_no:
        plan.skid_no = skid_no
        plan.save(update_fields=['skid_no', 'updated_at'])

    ok, msg = _dispatch_single(plan, _current_user(request))
    return _ok({'result': ok, 'message': msg}) if ok else _err(msg, code=500)


# ==================== PLC 状态 ====================

@require_GET
def api_plc_status(request):
    """查询 PLC 连接状态"""
    plc = PLCCommunicator()
    result = plc.test_connection()
    return _ok({
        'connected': result['success'],
        'detail': result.get('message') or result.get('error'),
        'config': {
            'ip': plc.config.get('ip'),
            'rack': plc.config.get('rack'),
            'slot': plc.config.get('slot'),
            'port': plc.config.get('tcpport'),
        },
        'server_time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    })


@csrf_exempt
@require_POST
def api_plc_tick(request):
    """触发一次 PLC 轮询-下发循环（供上位机或调度器定时调用）"""
    from .views import auto_dispatch_tick
    # 复用内部实现
    return auto_dispatch_tick(request)


# ==================== 扫码枪接口预留 ====================

@csrf_exempt
def api_scanner_push(request):
    """
    扫码枪数据推送接口（预留）

    当前仅记录上送的条码，不做业务处理。
    后续接入时按实际型号扩展（USB键盘口 / 串口 / 网口TCP / HTTP）。
    """
    code = request.GET.get('code') or request.POST.get('code') or ''
    if not code:
        try:
            body = json.loads(request.body.decode('utf-8')) if request.body else {}
            code = body.get('code', '')
        except Exception:
            code = ''

    if not code:
        return _err('缺少 code 参数')

    # TODO: 后续扩展 - 按条码查计划 / 绑定滑橇 / 触发下发
    return _ok({'code': code, 'received_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S')})
