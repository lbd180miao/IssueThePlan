# 滑橇计划工艺匹配 + 模拟数据完善设计

- 日期：2026-05-07
- 模块：`orders`（涂装线 IssueThePlan）
- 关联 memory：`architecture_skid_binding.md`（动态绑定模式不变）

## 1. 背景与问题

当前滑橇级生产计划生成流程（`orders/views.py:_generate_skid_plans_for_queryset`）从 `MappingTable` 用 `(产品编码, 车型, 颜色)` 三元组匹配工艺四件套（程序号 / 底漆 / 色漆 / 清漆）冗余拷贝到 `SkidProductionPlan`。运行时 `auto_dispatch_tick` 走 PLC 请求信号 → 读滑橇号 → FIFO 取下一条计划 → 绑定 → 下发的动态绑定流程，符合既有约定，本次不动。

问题集中在"映射缺失"分支：`_autofill_missing_mappings` 已经会为缺映射的产品建一条 stub（`program_no=''`、漆值=`'0'`），但这种 stub 工艺字段不全，下发到 PLC 必然失败。结果是滑橇计划生成出来"看似可用、实际下不了发"，演示和调试也走不通完整流程。

## 2. 目标

- 缺映射时由系统**模拟**出一份**可下发**的工艺数据，让滑橇计划行字段始终完整
- 模拟数据**明显可识别**：在映射表 / 滑橇计划 / 现场显示屏三处都让人一眼看出"这是模拟，不是真值"
- 手动下发模拟行需**二次确认**；自动模式下不区分（选了 auto 模式即视为已确认）
- 不破坏既有动态绑定语义：`auto_dispatch_tick` 流程及 `MappingTable` 不增加 `skid_no` 字段的约定保持不变

## 3. 非目标

- 不改 PLC 通信协议 / 点位表
- 不重构 `dispatch_to_plc` / `auto_dispatch_tick` 主流程
- 不动 `ProductionPlan` / `ProductionRecord` 表结构（生产记录是事实记录，不需要 is_simulated）
- 不引入"模拟数据下发开关"等额外配置（按方案 A，自动模式直接放行）

## 4. 数据模型变更

### 4.1 `MappingTable`
新增字段：
```python
is_simulated = models.BooleanField(default=False, db_index=True, verbose_name='是否模拟数据')
```
- True：系统在缺映射时占位生成
- False：人工录入或人工编辑过工艺字段（编辑即"转正"，见 §5.5）
- 加 `db_index`：列表筛选 / 数量统计要按此字段过滤

### 4.2 `SkidProductionPlan`
新增字段：
```python
is_simulated = models.BooleanField(default=False, db_index=True, verbose_name='工艺是否模拟')
```
- 生成时从 `MappingTable.is_simulated` **拷贝**过来（与 `program_no/primer/base_coat/clear_coat` 同样的冗余策略）
- **拷贝后锁定**：MappingTable 后续 `is_simulated` 改 False，已生成的 SkidProductionPlan 行不跟着变。要让滑橇计划用真工艺，必须删掉重生成。该规则与现有"工艺四件套冗余、改 mapping 不影响已生成行"完全一致。

### 4.3 模拟数据占位约定（写进 `IssueThePlan/settings.py`）
```python
SIMULATED_MAPPING_DEFAULTS = {
    'program_no_prefix': 'SIM-',   # 实际写入：SIM-{product_code}
    'primer':            'SIM_PRIMER',
    'base_coat':         'SIM_BASE',
    'clear_coat':        'SIM_CLEAR',
    'parts_per_skid':    6,        # 兜底默认
}
```
- 程序号带 `product_code` 后缀，PLC 端日志可定位是哪个料号在测
- 放 settings 而不是写死，方便现场 / 测试调整

### 4.4 不动的内容
- `MappingTable` 的 PK / `unique_together` / 既有索引
- `SkidProductionPlan` 的 PK / 现有索引
- `_ensure_empty_skid_mappings`：空橇 / 粘尘撬 / 净化橇模板是真实工艺组合，不属于模拟范畴，依然 `is_simulated=False`
- `ProductionPlan`、`ProductionRecord` 表结构

## 5. 业务逻辑变更

### 5.1 `_autofill_missing_mappings`（`orders/views.py:270`）
现在 stub 默认值改为 `SIMULATED_MAPPING_DEFAULTS`：
```python
sim = settings.SIMULATED_MAPPING_DEFAULTS
MappingTable.objects.create(
    product_code=p.product_code,
    vehicle_model=p.vehicle_model,
    color=p.color,
    product_name=p.product_name,
    program_no=f"{sim['program_no_prefix']}{p.product_code}",
    primer=sim['primer'],
    base_coat=sim['base_coat'],
    clear_coat=sim['clear_coat'],
    parts_per_skid=parts,
    is_simulated=True,
)
```
返回值结构 `(stub_count, stub_codes)` 不变，调用方文案改成"模拟映射"（见 §5.7）。

### 5.2 `_generate_skid_plans_for_queryset`（`orders/views.py:311`）
拷贝 `is_simulated`：
```python
SkidProductionPlan.objects.create(
    ...,
    program_no=mapping.program_no,
    primer=mapping.primer,
    base_coat=mapping.base_coat,
    clear_coat=mapping.clear_coat,
    is_simulated=mapping.is_simulated,
)
```
"未找到映射" 这条 errors 实际不会再触发（`_autofill_missing_mappings` 保证查得到），但保留分支用作兜底。

**返回值变更**：`_generate_skid_plans_for_queryset` 由 `(created_count, errors)` 扩展为 `(created_count, simulated_count, errors)`；调用方 `generate_skid_plans` 视图同步解包，`simulated_count` 用于 §5.7 文案。

### 5.3 手动下发 `dispatch_to_plc`（`orders/views.py:1296`）
后端：
```python
confirm_sim = request.POST.get('confirm_simulated') == '1'
if plan.is_simulated and not confirm_sim:
    return JsonResponse({
        'success': False,
        'code': 'NEED_CONFIRM_SIMULATED',
        'message': '该计划工艺为模拟数据，再次点击下发即视为确认',
    })
# 其余流程不变
```
`_dispatch_single` 不变。

### 5.4 自动下发 `auto_dispatch_tick`（`orders/views.py:1331`）
- 流程**不动**（FIFO + 动态绑定）
- 返回 JSON 增加 `is_simulated` 字段，供 dashboard 前端高亮
- 若是模拟下发，`ProductionRecord.plc_feedback` 字符串前缀拼 `[SIMULATED] `（成功失败两条路径都拼），不加新字段，便于半年内追溯查询

### 5.5 MappingTable 编辑即"转正"
在 mapping 编辑视图保存逻辑里（找现有视图函数；如未提供编辑视图则用 admin / form 的 save 钩子）：
- 保存时若原 `is_simulated=True`，对比表单提交的工艺四件套：
  - 转正条件：四个字段中任一字段**非空** 且 **不再是 SIM 占位值**（`program_no` 非空且不以 `SIM-` 开头；或 `primer` 非空且不等于 `SIM_PRIMER`；或 `base_coat` 非空且不等于 `SIM_BASE`；或 `clear_coat` 非空且不等于 `SIM_CLEAR`）→ 设 `is_simulated=False`
  - 否则保持 True（用户没真改工艺；空值不算转正，避免清空被误判为真实数据）
- 写一条 `PlanModification(target_type='mapping', field_name='is_simulated', old=True, new=False)`，符合现有审计约定
- **不影响**已生成的 SkidProductionPlan（按 §4.2 锁定规则）

### 5.6 一次性数据迁移（migration RunPython）
随新增字段的 migration 一起跑，把现存旧 stub 回迁：
```python
def backfill(apps, schema_editor):
    Mapping = apps.get_model('orders', 'MappingTable')
    Skid    = apps.get_model('orders', 'SkidProductionPlan')
    sim = settings.SIMULATED_MAPPING_DEFAULTS  # 从 settings 读

    # MappingTable 老 stub：program_no 为空 视为模拟
    for m in Mapping.objects.filter(program_no='').iterator():
        m.program_no = f"{sim['program_no_prefix']}{m.product_code}"
        m.primer = sim['primer']
        m.base_coat = sim['base_coat']
        m.clear_coat = sim['clear_coat']
        m.is_simulated = True
        m.save(update_fields=['program_no', 'primer', 'base_coat', 'clear_coat', 'is_simulated'])

    # SkidProductionPlan 老数据同样回填
    for s in Skid.objects.filter(program_no='').iterator():
        s.program_no = f"{sim['program_no_prefix']}{s.product_code}"
        s.primer = sim['primer']
        s.base_coat = sim['base_coat']
        s.clear_coat = sim['clear_coat']
        s.is_simulated = True
        s.save(update_fields=['program_no', 'primer', 'base_coat', 'clear_coat', 'is_simulated'])
```
反向迁移仅 drop 字段（不可逆数据回滚——已经把空字符串回填了 SIM-* 值，回滚 migration 不还原），现场升级前应做一次 sqlite 备份。

### 5.7 文案变更
`generate_skid_plans` 视图（`orders/views.py:1164`）：
- `messages.warning` 旧文案：`"自动新增{n}条 stub 映射（程序号/漆值待补）：{preview}"`
- 新文案：`"自动新增{n}条模拟映射：{preview}。模拟工艺仅用于演示/调试，正式投产请去映射表管理页补真值"`
- `messages.success` 旧文案：`"成功生成{n}条滑橇计划"`
- 新文案（m=本次生成的模拟行数，m>0 时拼接）：`"成功生成{n}条滑橇计划（含{m}条模拟工艺）"`

## 6. UI 变更

### 6.1 映射表管理页 `mapping_table_list.html`
- 表格新增 "数据来源" 列：`is_simulated=True` 显示红色徽章 "模拟"，否则灰色徽章 "真实"
- 顶部筛选器：`全部 / 只看模拟 / 只看真实` 三选一
- 顶部统计条：`真实 N1 条 · 模拟 N2 条`，N2>0 整条变橙色
- 模拟行的 `program_no` 单元格：等宽字体 + 浅黄底色

### 6.2 滑橇级计划详情页 `skid_production_plan_detail.html`
- 模拟行整行加浅黄底色 + 行首加 ⚠ 图标 + tooltip "该行工艺为模拟数据"
- "下发"按钮文案：模拟行显示 "下发(模拟)"
- 下发按钮 onclick：先 fetch；若返回 `code='NEED_CONFIRM_SIMULATED'` 弹 `confirm("⚠️ 该滑橇计划是模拟数据，下发到 PLC 仅用于演示/调试，确认继续？")`，确认后带 `confirm_simulated=1` 重发
- 顶部 banner（本批次模拟行计数 N>0 时）：橙色提示条 "本批次共 N 行工艺为模拟数据，建议补全映射后重生成"

### 6.3 现场显示屏 `dashboard.html`
- 当前下发面板：`is_simulated=True` 时整面板加红色"模拟下发"水印（半透明斜文字）
- 队列列表：模拟的行号前加 ⚠
- `dashboard_state` JSON 接口在 `current` 与 `queue` 项里附 `is_simulated` 字段

## 7. 错误处理

- **MappingTable 唯一约束冲突**：`_autofill_missing_mappings` 已用 seen 集合 + filter exists 双重防重，新代码不变
- **migration 回填空字符串场景**：仅当 `program_no=''` 才回填，不会覆盖现网真实工艺
- **PLC 写入失败**（`_dispatch_single` 已有处理）：模拟行下发失败照常 `status='failed'`、`ProductionRecord.plc_result='failed'`，feedback 字符串前缀仍为 `[SIMULATED] `
- **二次确认绕过**：后端必须强制校验 `is_simulated and not confirm_simulated`，前端 confirm 仅是 UX，不依赖前端
- **MappingTable 编辑后 is_simulated 转正、但漆值实际还是 SIM_***：约定漆值字段被改为非 SIM_* 值才转正；用户只改 product_name 不会触发，符合预期

## 8. 测试计划

### 8.1 单元测试（`orders/tests.py`）
1. `test_autofill_creates_simulated_mapping` — 缺映射的产品 → 建出 `is_simulated=True` 的行，program_no 形如 `SIM-{code}`
2. `test_skid_plan_inherits_is_simulated` — mapping 是模拟的 → 生成的 SkidProductionPlan 也带 `is_simulated=True`
3. `test_skid_plan_keeps_is_simulated_after_mapping_edit` — 改 mapping 工艺值 → mapping 转 False，但已生成的 SkidProductionPlan 保持 True（验证冗余规则）
4. `test_dispatch_blocks_without_confirm` — 下发模拟行不带 `confirm_simulated` → 返回 `code='NEED_CONFIRM_SIMULATED'`、`success=False`、未调 PLC
5. `test_dispatch_with_confirm_proceeds` — 带 `confirm_simulated=1` → 进入 `_dispatch_single`（mock PLC 让它返回 success），`ProductionRecord.plc_feedback` 以 `[SIMULATED]` 开头
6. `test_mapping_edit_clears_is_simulated` — 把 SIM-* 改成真实程序号并保存 → mapping `is_simulated` 自动转 False，`PlanModification` 记一条
7. `test_data_migration_backfills_old_stubs` — 在 migration 测里建一条 `program_no=''` 的旧 stub → 跑 migration → 应被改成 SIM-* + `is_simulated=True`
8. `test_auto_dispatch_returns_is_simulated_flag` — `auto_dispatch_tick` 取到模拟行 → 响应 JSON 含 `is_simulated=True`

### 8.2 手动验证清单（spec 之外的现场验证）
- 导入一份缺部分映射的 Excel → 生成滑橇计划 → 检查警告条文案
- 在映射表管理页点开模拟行 → 看到红色徽章 + 浅黄底色 + 顶部计数
- 滑橇计划详情页点 "下发(模拟)" → 弹二次确认 → 确认后下发成功，`ProductionRecord.plc_feedback` 前缀为 `[SIMULATED]`
- dashboard 上看到"模拟下发"水印 + 队列 ⚠ 标记
- 把模拟映射的工艺值改成真实值并保存 → 徽章变 "真实"；新生成的滑橇计划 `is_simulated=False`；旧已存在的滑橇计划 `is_simulated=True` 保持不变

## 9. 兼容性 / 回滚

- 字段都是 `BooleanField(default=False)`，老数据由 §5.6 回填到 True
- 反向 migration 只 drop 字段，不还原回填的字符串数据；升级前需备份 `db.sqlite3`
- 若上线后现场觉得"二次确认"烦，可把前端 `confirm()` 改 toast，**后端校验保留**（防止误用）
- `auto_dispatch_tick` 流程未改，PLC 端无感知

## 10. 工程量估计

- migration（新字段 + 回填）：1 个文件
- `views.py` 改动：3 处函数（autofill、generate、dispatch），约 30~50 行
- `mapping` 编辑视图保存钩子：约 10 行
- 模板：3 个文件改动（mapping_table_list / skid_production_plan_detail / dashboard）
- 单元测试：8 条，约 200 行
- 总体：1~2 个工作日实现 + 自测

## 11. 不做的事（YAGNI 清单）

- 不加"模拟数据下发开关" — 选自动模式即确认
- 不加 `is_simulated` 到 `ProductionPlan` / `ProductionRecord`
- 不引入"模拟数据自动转正"的批量任务 — 现场编辑触发即可
- 不重构现有 stub 检测逻辑 — 仍用 `seen` 集合 + filter exists
