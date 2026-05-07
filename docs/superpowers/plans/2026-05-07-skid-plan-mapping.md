# 滑橇计划工艺匹配 + 模拟数据完善 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 `_autofill_missing_mappings` 在缺映射时生成可下发的模拟工艺数据（带 SIM-* 占位 + `is_simulated=True` 标记），并把标记一路传到 `SkidProductionPlan`、UI 和 `ProductionRecord`，使滑橇计划字段始终完整、模拟下发明显可识别。`auto_dispatch_tick` 动态绑定流程不动。

**Architecture:** 在 `MappingTable` 与 `SkidProductionPlan` 各加一个 `is_simulated: BooleanField`；新 stub 用 `settings.SIMULATED_MAPPING_DEFAULTS` 占位；生成滑橇计划时把 mapping 的 `is_simulated` 拷贝到 skid plan 行（与既有"工艺四件套冗余"策略一致）；手动下发遇模拟行需 `confirm_simulated=1`，自动模式不区分；映射编辑保存时若工艺值不再是 SIM 占位则自动转正；`ProductionRecord.plc_feedback` 在模拟行下发时前缀 `[SIMULATED] `。

**Tech Stack:** Django 6.0.4 (stock test framework via `python manage.py test`)、SQLite、Bootstrap 5 前端模板、snap7（PLC 通信，测试中 mock）。

**Spec:** `docs/superpowers/specs/2026-05-07-skid-plan-mapping-design.md`

---

## File Structure

| 路径 | 操作 | 责任 |
|---|---|---|
| `IssueThePlan/settings.py` | Modify | 新增 `SIMULATED_MAPPING_DEFAULTS` 常量 |
| `orders/models.py` | Modify | `MappingTable.is_simulated`、`SkidProductionPlan.is_simulated` |
| `orders/migrations/0006_simulated_mapping.py` | Create | 加字段 + RunPython 回填旧 stub |
| `orders/views.py` | Modify | 改 `_autofill_missing_mappings`、`_generate_skid_plans_for_queryset`、`generate_skid_plans`、`dispatch_to_plc`、`_dispatch_single`、`auto_dispatch_tick`、`mapping_table_list`、`mapping_table_edit`、`dashboard_state` |
| `orders/tests.py` | Modify | 新增 8 条单元测试 |
| `templates/orders/mapping_table_list.html` | Modify | 列表加"模拟/真实"徽章 + 筛选器 + 顶部统计 |
| `templates/orders/skid_production_plan_detail.html` | Modify | 模拟行高亮 + 下发二次确认 + 顶部 banner |
| `templates/orders/dashboard.html` | Modify | "模拟下发"水印 + 队列 ⚠ 标记 |

不动：`orders/forms.py`（`is_simulated` 不让用户直接编辑，由 view 层自动维护）、`plc_comm.py`、`ProductionPlan` / `ProductionRecord` 模型结构。

---

## Task 1: 加 settings 常量与模型字段

**Files:**
- Modify: `IssueThePlan/settings.py`（在 `EMPTY_SKID_TEMPLATES` 后面追加）
- Modify: `orders/models.py:99-120`（`MappingTable`）、`orders/models.py:123-179`（`SkidProductionPlan`）

- [ ] **Step 1: 加 `SIMULATED_MAPPING_DEFAULTS` 到 settings**

在 `IssueThePlan/settings.py` 文件末尾（`EMPTY_SKID_ALIASES` 字典之后）追加：

```python
# 缺映射时使用的模拟工艺占位（演示/调试用，前端高亮警示）
# program_no 实际写入：SIMULATED_MAPPING_DEFAULTS['program_no_prefix'] + product_code
# 如：SIM-PRD001
SIMULATED_MAPPING_DEFAULTS = {
    'program_no_prefix': 'SIM-',
    'primer':            'SIM_PRIMER',
    'base_coat':         'SIM_BASE',
    'clear_coat':        'SIM_CLEAR',
    'parts_per_skid':    6,
}
```

- [ ] **Step 2: 在 `MappingTable` 加 `is_simulated` 字段**

在 `orders/models.py` 的 `MappingTable` 里 `parts_per_skid` 字段下方插入：

```python
    is_simulated = models.BooleanField(default=False, db_index=True, verbose_name='是否模拟数据')
```

最终该字段块附近形如：

```python
    parts_per_skid = models.IntegerField(verbose_name='每橇挂件数')
    is_simulated = models.BooleanField(default=False, db_index=True, verbose_name='是否模拟数据')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
```

- [ ] **Step 3: 在 `SkidProductionPlan` 加 `is_simulated` 字段**

在 `orders/models.py` 的 `SkidProductionPlan` 里 `clear_coat` 字段下方插入：

```python
    is_simulated = models.BooleanField(default=False, db_index=True, verbose_name='工艺是否模拟')
```

最终该字段块附近形如：

```python
    clear_coat = models.CharField(max_length=50, blank=True, default='0', verbose_name='清漆')
    is_simulated = models.BooleanField(default=False, db_index=True, verbose_name='工艺是否模拟')
    status = models.CharField(...)
```

- [ ] **Step 4: 用 makemigrations 生成迁移**

Run: `python manage.py makemigrations orders`
Expected: 输出 `Migrations for 'orders':\n  orders\migrations\0006_<auto-name>.py\n    - Add field is_simulated to mappingtable\n    - Add field is_simulated to skidproductionplan`

- [ ] **Step 5: 把生成的迁移文件改名 + 留作下一任务追加 RunPython**

- 把 `orders/migrations/0006_<auto-name>.py` 重命名为 `orders/migrations/0006_simulated_mapping.py`（用本地资源管理器或 `git mv`）
- 暂不运行 migrate（下一任务再加 RunPython 后一起跑）

- [ ] **Step 6: Commit**

```bash
git add IssueThePlan/settings.py orders/models.py orders/migrations/0006_simulated_mapping.py
git commit -m "feat(orders): add is_simulated field to mapping & skid plan models"
```

---

## Task 2: 数据迁移回填旧 stub

**Files:**
- Modify: `orders/migrations/0006_simulated_mapping.py`（追加 RunPython）
- Modify: `orders/tests.py:1-3`（新增第一条测试）

- [ ] **Step 1: 在 0006 迁移文件追加 RunPython 回填函数**

把 `orders/migrations/0006_simulated_mapping.py` 改成这种结构（保留 makemigrations 生成的 AddField 两条不动，只追加 backfill 函数和 RunPython 操作）：

```python
from django.db import migrations, models
from django.conf import settings


def _backfill_simulated(apps, schema_editor):
    """旧 stub（program_no='') 一律回填为 SIM-* + is_simulated=True"""
    MappingTable = apps.get_model('orders', 'MappingTable')
    SkidProductionPlan = apps.get_model('orders', 'SkidProductionPlan')
    sim = getattr(settings, 'SIMULATED_MAPPING_DEFAULTS', {
        'program_no_prefix': 'SIM-',
        'primer': 'SIM_PRIMER',
        'base_coat': 'SIM_BASE',
        'clear_coat': 'SIM_CLEAR',
    })
    prefix = sim['program_no_prefix']

    for m in MappingTable.objects.filter(program_no='').iterator():
        m.program_no = f"{prefix}{m.product_code}"
        m.primer = sim['primer']
        m.base_coat = sim['base_coat']
        m.clear_coat = sim['clear_coat']
        m.is_simulated = True
        m.save(update_fields=['program_no', 'primer', 'base_coat', 'clear_coat', 'is_simulated'])

    for s in SkidProductionPlan.objects.filter(program_no='').iterator():
        s.program_no = f"{prefix}{s.product_code}"
        s.primer = sim['primer']
        s.base_coat = sim['base_coat']
        s.clear_coat = sim['clear_coat']
        s.is_simulated = True
        s.save(update_fields=['program_no', 'primer', 'base_coat', 'clear_coat', 'is_simulated'])


def _noop(apps, schema_editor):
    """反向迁移：仅 drop 字段，不还原回填的字符串"""
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0005_alter_skidproductionplan_options_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='mappingtable',
            name='is_simulated',
            field=models.BooleanField(db_index=True, default=False, verbose_name='是否模拟数据'),
        ),
        migrations.AddField(
            model_name='skidproductionplan',
            name='is_simulated',
            field=models.BooleanField(db_index=True, default=False, verbose_name='工艺是否模拟'),
        ),
        migrations.RunPython(_backfill_simulated, reverse_code=_noop),
    ]
```

注意：保留 makemigrations 生成的 `AddField` 两条，仅在末尾追加 `RunPython`。

- [ ] **Step 2: 写测试 `test_data_migration_backfills_old_stubs`**

在 `orders/tests.py` 文件改成：

```python
from django.test import TestCase
from django.conf import settings as dj_settings
from orders.models import MappingTable, SkidProductionPlan


class DataMigrationBackfillTest(TestCase):
    """0006 迁移把旧 stub（program_no='') 转成 SIM-* + is_simulated=True"""

    def test_data_migration_backfills_old_stubs(self):
        # 直接调用迁移里的 _backfill 函数（导入私有函数；模拟旧 stub 状态）
        from orders.migrations import _0006_simulated_mapping_helpers as h  # 见下一步说明

        # arrange：模拟"老格式"的 stub 行（程序号空字符串、漆值'0'）
        m = MappingTable.objects.create(
            product_code='OLDPRD', vehicle_model='V1', color='红',
            product_name='旧产品', program_no='', primer='0', base_coat='0',
            clear_coat='0', parts_per_skid=4, is_simulated=False,
        )
        s = SkidProductionPlan.objects.create(
            source_spray_order=1, product_code='OLDPRD', vehicle_model='V1',
            product_name='旧产品', color='红', planned_quantity=10, skid_count=2,
            parts_per_skid=4, program_no='', primer='0', base_coat='0', clear_coat='0',
            batch_no='B001', is_simulated=False,
        )

        # act：跑回填
        h.run_backfill(MappingTable, SkidProductionPlan)

        # assert
        m.refresh_from_db()
        s.refresh_from_db()
        self.assertEqual(m.program_no, 'SIM-OLDPRD')
        self.assertEqual(m.primer, dj_settings.SIMULATED_MAPPING_DEFAULTS['primer'])
        self.assertTrue(m.is_simulated)
        self.assertEqual(s.program_no, 'SIM-OLDPRD')
        self.assertTrue(s.is_simulated)
```

- [ ] **Step 3: 把回填函数抽到可导入的 helper 模块**

迁移内的内嵌函数测试不到。新建 `orders/migrations/_0006_simulated_mapping_helpers.py`：

```python
"""0006 迁移的回填逻辑抽出来，方便单元测试直接调用。"""
from django.conf import settings


def run_backfill(MappingTable, SkidProductionPlan):
    sim = getattr(settings, 'SIMULATED_MAPPING_DEFAULTS', {
        'program_no_prefix': 'SIM-',
        'primer': 'SIM_PRIMER',
        'base_coat': 'SIM_BASE',
        'clear_coat': 'SIM_CLEAR',
    })
    prefix = sim['program_no_prefix']

    for m in MappingTable.objects.filter(program_no='').iterator():
        m.program_no = f"{prefix}{m.product_code}"
        m.primer = sim['primer']
        m.base_coat = sim['base_coat']
        m.clear_coat = sim['clear_coat']
        m.is_simulated = True
        m.save(update_fields=['program_no', 'primer', 'base_coat', 'clear_coat', 'is_simulated'])

    for s in SkidProductionPlan.objects.filter(program_no='').iterator():
        s.program_no = f"{prefix}{s.product_code}"
        s.primer = sim['primer']
        s.base_coat = sim['base_coat']
        s.clear_coat = sim['clear_coat']
        s.is_simulated = True
        s.save(update_fields=['program_no', 'primer', 'base_coat', 'clear_coat', 'is_simulated'])
```

然后把 `orders/migrations/0006_simulated_mapping.py` 里的 `_backfill_simulated` 改成代理：

```python
def _backfill_simulated(apps, schema_editor):
    from ._0006_simulated_mapping_helpers import run_backfill
    MappingTable = apps.get_model('orders', 'MappingTable')
    SkidProductionPlan = apps.get_model('orders', 'SkidProductionPlan')
    run_backfill(MappingTable, SkidProductionPlan)
```

- [ ] **Step 4: 跑迁移**

Run: `python manage.py migrate orders`
Expected: 输出 `Applying orders.0006_simulated_mapping... OK`

- [ ] **Step 5: 跑测试**

Run: `python manage.py test orders.tests.DataMigrationBackfillTest -v 2`
Expected: `OK` (1 test)

- [ ] **Step 6: Commit**

```bash
git add orders/migrations/0006_simulated_mapping.py orders/migrations/_0006_simulated_mapping_helpers.py orders/tests.py
git commit -m "feat(orders): backfill old stub mappings to SIM-* + is_simulated"
```

---

## Task 3: 改 `_autofill_missing_mappings` 用模拟占位

**Files:**
- Modify: `orders/views.py:270-308`（函数 `_autofill_missing_mappings`）
- Modify: `orders/tests.py`（追加 `AutofillMissingMappingsTest`）

- [ ] **Step 1: 写失败的测试 `test_autofill_creates_simulated_mapping`**

在 `orders/tests.py` 末尾追加：

```python
from orders.views import _autofill_missing_mappings, _ensure_empty_skid_mappings
from orders.models import ProductionPlan


class AutofillMissingMappingsTest(TestCase):
    """缺映射时自动新增 SIM-* + is_simulated=True 的 stub"""

    def test_autofill_creates_simulated_mapping(self):
        plan = ProductionPlan.objects.create(
            batch_no='B001', spray_order=1, product_code='NEWPRD',
            vehicle_model='V2', product_name='新品', color='蓝',
            planned_quantity=12, skid_count=2,
        )

        count, codes = _autofill_missing_mappings([plan])

        self.assertEqual(count, 1)
        m = MappingTable.objects.get(product_code='NEWPRD', vehicle_model='V2', color='蓝')
        self.assertEqual(m.program_no, 'SIM-NEWPRD')
        self.assertEqual(m.primer, dj_settings.SIMULATED_MAPPING_DEFAULTS['primer'])
        self.assertEqual(m.base_coat, dj_settings.SIMULATED_MAPPING_DEFAULTS['base_coat'])
        self.assertEqual(m.clear_coat, dj_settings.SIMULATED_MAPPING_DEFAULTS['clear_coat'])
        self.assertTrue(m.is_simulated)
        self.assertEqual(m.parts_per_skid, 6)  # ceil(12/2)
```

- [ ] **Step 2: 运行测试看它失败**

Run: `python manage.py test orders.tests.AutofillMissingMappingsTest -v 2`
Expected: FAIL — 当前 `program_no=''`、`is_simulated=False`，断言不通过

- [ ] **Step 3: 修改 `_autofill_missing_mappings`**

`orders/views.py:270-308` 范围内，把 `MappingTable.objects.create(...)` 这段改成：

```python
        sim = dj_settings.SIMULATED_MAPPING_DEFAULTS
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

`views.py:24` 已经 `from django.conf import settings as dj_settings`，无需新增 import。

- [ ] **Step 4: 运行测试看它通过**

Run: `python manage.py test orders.tests.AutofillMissingMappingsTest -v 2`
Expected: `OK`

- [ ] **Step 5: Commit**

```bash
git add orders/views.py orders/tests.py
git commit -m "feat(orders): autofill missing mappings as SIM-* simulated stubs"
```

---

## Task 4: 拷贝 `is_simulated` 到 `SkidProductionPlan` + 扩展返回值

**Files:**
- Modify: `orders/views.py:311-371`（`_generate_skid_plans_for_queryset`）
- Modify: `orders/views.py:1164-1215`（`generate_skid_plans` 视图，更新文案 + 解包新返回值）
- Modify: `orders/tests.py`（追加 `GenerateSkidPlanTest`）

- [ ] **Step 1: 写失败的测试 `test_skid_plan_inherits_is_simulated`**

在 `orders/tests.py` 末尾追加：

```python
from orders.views import _generate_skid_plans_for_queryset


class GenerateSkidPlanTest(TestCase):
    def test_skid_plan_inherits_is_simulated(self):
        # 真实 mapping 一条、模拟 mapping 一条
        MappingTable.objects.create(
            product_code='REAL', vehicle_model='V', color='白',
            product_name='真', program_no='P001', primer='底1',
            base_coat='色1', clear_coat='清1', parts_per_skid=4,
            is_simulated=False,
        )
        MappingTable.objects.create(
            product_code='SIM', vehicle_model='V', color='白',
            product_name='模拟', program_no='SIM-SIM', primer='SIM_PRIMER',
            base_coat='SIM_BASE', clear_coat='SIM_CLEAR', parts_per_skid=4,
            is_simulated=True,
        )
        plans = [
            ProductionPlan.objects.create(
                batch_no='B', spray_order=1, product_code='REAL',
                vehicle_model='V', product_name='真', color='白',
                planned_quantity=4, skid_count=1,
            ),
            ProductionPlan.objects.create(
                batch_no='B', spray_order=2, product_code='SIM',
                vehicle_model='V', product_name='模拟', color='白',
                planned_quantity=4, skid_count=1,
            ),
        ]

        created, simulated, errors = _generate_skid_plans_for_queryset(plans, 'B')

        self.assertEqual(created, 2)
        self.assertEqual(simulated, 1)
        self.assertEqual(errors, [])
        self.assertFalse(SkidProductionPlan.objects.get(product_code='REAL').is_simulated)
        self.assertTrue(SkidProductionPlan.objects.get(product_code='SIM').is_simulated)
```

- [ ] **Step 2: 运行测试看它失败**

Run: `python manage.py test orders.tests.GenerateSkidPlanTest -v 2`
Expected: FAIL — 当前返回是 2-tuple；解包成 3 个变量会 ValueError

- [ ] **Step 3: 修改 `_generate_skid_plans_for_queryset`**

`orders/views.py:311-371`，主要两处改动：

a. 在循环顶部初始化 `simulated_count = 0`：

```python
def _generate_skid_plans_for_queryset(plans, batch_no):
    """1:1 生成滑橇级计划：每行 ProductionPlan → 一行 SkidProductionPlan。

    本行 skid_count（总橇数）+ dispatched_count（已下发橇数=0）跟踪进度。
    返回 (created_count, simulated_count, errors_list)。
    """
    created_count = 0
    simulated_count = 0
    errors = []
```

b. `SkidProductionPlan.objects.create(...)` 调用里加 `is_simulated=mapping.is_simulated,`，并在 create 之后累加：

```python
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
            is_simulated=mapping.is_simulated,
            batch_no=batch_no or plan.batch_no,
            status='pending',
        )
        created_count += 1
        if mapping.is_simulated:
            simulated_count += 1

    return created_count, simulated_count, errors
```

- [ ] **Step 4: 改调用方 `generate_skid_plans` 视图（views.py:1182）解包新返回值 + 更新文案**

把 `orders/views.py:1182` 那行：

```python
created_count, errors = _generate_skid_plans_for_queryset(plans, batch_no)
```

改成：

```python
created_count, simulated_count, errors = _generate_skid_plans_for_queryset(plans, batch_no)
```

并把 `messages.warning` 文案（`orders/views.py:1185-1189` 区域）：

```python
                if stub_count > 0:
                    preview = '; '.join(stub_codes[:5]) + ('…' if stub_count > 5 else '')
                    messages.warning(
                        request,
                        f'自动新增{stub_count}条 stub 映射（程序号/漆值待补）：{preview}'
                    )
```

改成：

```python
                if stub_count > 0:
                    preview = '; '.join(stub_codes[:5]) + ('…' if stub_count > 5 else '')
                    messages.warning(
                        request,
                        f'自动新增{stub_count}条模拟映射：{preview}。'
                        f'模拟工艺仅用于演示/调试，正式投产请去映射表管理页补真值'
                    )
```

把 `messages.success` 文案（`orders/views.py:1193-1194` 区域）：

```python
                else:
                    messages.success(request, f'成功生成{created_count}条滑橇计划')
```

改成：

```python
                else:
                    suffix = f'（含{simulated_count}条模拟工艺）' if simulated_count > 0 else ''
                    messages.success(request, f'成功生成{created_count}条滑橇计划{suffix}')
```

注意 `messages.warning(request, f'生成{created_count}条。问题: ...')` 那条 errors 分支也要保留 `simulated_count` 的解包，但文案不变（错误优先）。

- [ ] **Step 5: 跑测试**

Run: `python manage.py test orders.tests.GenerateSkidPlanTest -v 2`
Expected: `OK`

- [ ] **Step 6: 跑全部测试确保没破坏其他**

Run: `python manage.py test orders -v 2`
Expected: 全部 PASS

- [ ] **Step 7: Commit**

```bash
git add orders/views.py orders/tests.py
git commit -m "feat(orders): cascade is_simulated from mapping to skid plan"
```

---

## Task 5: 手动下发模拟行需 `confirm_simulated`

**Files:**
- Modify: `orders/views.py:1296-1316`（`dispatch_to_plc` 视图）
- Modify: `orders/tests.py`（追加 `DispatchConfirmTest`）

- [ ] **Step 1: 写失败的测试**

在 `orders/tests.py` 末尾追加：

```python
from unittest.mock import patch
from django.urls import reverse


class DispatchConfirmTest(TestCase):
    """模拟行下发需要 confirm_simulated；真实行不需要"""

    def setUp(self):
        self.sim_plan = SkidProductionPlan.objects.create(
            source_spray_order=1, product_code='SIM', vehicle_model='V',
            product_name='模拟', color='白', planned_quantity=4, skid_count=1,
            parts_per_skid=4, program_no='SIM-SIM', primer='SIM_PRIMER',
            base_coat='SIM_BASE', clear_coat='SIM_CLEAR', batch_no='B',
            is_simulated=True, skid_no='SK001',
        )

    def test_dispatch_blocks_without_confirm(self):
        url = reverse('orders:dispatch_to_plc')
        with patch('orders.views.PLCCommunicator') as mock_plc:
            resp = self.client.post(url, {'plan_id': self.sim_plan.pk})
        data = resp.json()
        self.assertFalse(data['success'])
        self.assertEqual(data.get('code'), 'NEED_CONFIRM_SIMULATED')
        # 没调 PLC
        mock_plc.assert_not_called()

    def test_dispatch_with_confirm_proceeds(self):
        url = reverse('orders:dispatch_to_plc')
        with patch('orders.views.PLCCommunicator') as mock_plc:
            mock_instance = mock_plc.return_value
            mock_instance.write_plan_data.return_value = {
                'success': True, 'feedback': 'OK',
            }
            resp = self.client.post(url, {
                'plan_id': self.sim_plan.pk,
                'confirm_simulated': '1',
            })
        data = resp.json()
        self.assertTrue(data['success'])
        # ProductionRecord 应该被建出来（feedback 前缀 [SIMULATED]，下个任务才加）
        self.assertEqual(ProductionRecord.objects.count(), 1)
```

注意顶部 import 区补：

```python
from orders.models import ProductionRecord
```

- [ ] **Step 2: 运行测试看它失败**

Run: `python manage.py test orders.tests.DispatchConfirmTest -v 2`
Expected: 第一个 FAIL（无 NEED_CONFIRM_SIMULATED 拦截，会进 `_dispatch_single` 但 mock 没配 → AttributeError 或别的错误均算 fail）

- [ ] **Step 3: 修改 `dispatch_to_plc`**

`orders/views.py:1296-1316`，把：

```python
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
    ...
```

改成：

```python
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

        # 模拟工艺二次确认（前端 confirm() 弹框后会带 confirm_simulated=1 重发）
        if plan.is_simulated and request.POST.get('confirm_simulated') != '1':
            return JsonResponse({
                'success': False,
                'code': 'NEED_CONFIRM_SIMULATED',
                'message': '该计划工艺为模拟数据，再次点击下发即视为确认',
            })

        ok, msg = _dispatch_single(plan, _current_user(request))
        return JsonResponse({'success': ok, 'message': msg})
    ...
```

- [ ] **Step 4: 跑测试**

Run: `python manage.py test orders.tests.DispatchConfirmTest -v 2`
Expected: `OK` (2 tests)

- [ ] **Step 5: Commit**

```bash
git add orders/views.py orders/tests.py
git commit -m "feat(orders): require confirm_simulated for manual simulated dispatch"
```

---

## Task 6: `_dispatch_single` 给模拟下发的 `ProductionRecord.plc_feedback` 加 `[SIMULATED]` 前缀 + `auto_dispatch_tick` 响应带 `is_simulated`

**Files:**
- Modify: `orders/views.py:1239-1293`（`_dispatch_single`）
- Modify: `orders/views.py:1331-1403`（`auto_dispatch_tick`）
- Modify: `orders/tests.py`（追加 `AutoDispatchSimulatedTest`）

- [ ] **Step 1: 写失败的测试**

在 `orders/tests.py` 末尾追加：

```python
class AutoDispatchSimulatedTest(TestCase):
    """auto_dispatch_tick 拿到模拟行时：响应带 is_simulated；ProductionRecord.plc_feedback 前缀 [SIMULATED]"""

    def test_auto_dispatch_returns_is_simulated_flag(self):
        SkidProductionPlan.objects.create(
            source_spray_order=1, product_code='SIM', vehicle_model='V',
            product_name='模拟', color='白', planned_quantity=4, skid_count=1,
            parts_per_skid=4, program_no='SIM-SIM', primer='SIM_PRIMER',
            base_coat='SIM_BASE', clear_coat='SIM_CLEAR', batch_no='B',
            is_simulated=True,
        )
        url = reverse('orders:auto_dispatch_tick')
        with patch('orders.views.PLCCommunicator') as mock_plc:
            mock_instance = mock_plc.return_value
            mock_instance.wait_for_request.return_value = {'success': True}
            mock_instance.read_skid_no.return_value = {'success': True, 'skid_no': 'SK001'}
            mock_instance.write_plan_data.return_value = {'success': True, 'feedback': 'OK'}
            resp = self.client.post(url)
        data = resp.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['action'], 'dispatched')
        self.assertTrue(data['is_simulated'])
        record = ProductionRecord.objects.first()
        self.assertTrue(record.plc_feedback.startswith('[SIMULATED]'))
```

- [ ] **Step 2: 运行测试看它失败**

Run: `python manage.py test orders.tests.AutoDispatchSimulatedTest -v 2`
Expected: FAIL — 当前响应没有 `is_simulated`、feedback 没前缀

- [ ] **Step 3: 修改 `_dispatch_single` 给 feedback 加前缀**

`orders/views.py:1239-1293`，在两处 `ProductionRecord.objects.create(...)` 调用前后构造 feedback。最干净的写法是在函数顶部计算 `prefix`，然后两条记录都用：

把：

```python
def _dispatch_single(plan, user):
    """..."""
    plc = PLCCommunicator()
    result = plc.write_plan_data(...)

    now = datetime.now()
    plan.dispatch_time = now
    plan.dispatch_user = user

    if result['success']:
        ...
        ProductionRecord.objects.create(
            ...,
            plc_result='success', plc_feedback=result.get('feedback', ''),
        )
        return True, plan.dispatch_result
    else:
        err = result.get('error', '下发失败')
        ...
        ProductionRecord.objects.create(
            ...,
            plc_result='failed', plc_feedback=err,
            error_message=err,
        )
        return False, err
```

改成：

```python
def _dispatch_single(plan, user):
    """..."""
    plc = PLCCommunicator()
    result = plc.write_plan_data(...)

    now = datetime.now()
    plan.dispatch_time = now
    plan.dispatch_user = user

    sim_prefix = '[SIMULATED] ' if plan.is_simulated else ''

    if result['success']:
        ...
        ProductionRecord.objects.create(
            ...,
            plc_result='success', plc_feedback=f"{sim_prefix}{result.get('feedback', '')}",
        )
        return True, plan.dispatch_result
    else:
        err = result.get('error', '下发失败')
        ...
        ProductionRecord.objects.create(
            ...,
            plc_result='failed', plc_feedback=f"{sim_prefix}{err}",
            error_message=err,
        )
        return False, err
```

（保留各处 `...` 内的现有逻辑不动；只改 `plc_feedback` 这一行）

- [ ] **Step 4: 修改 `auto_dispatch_tick` 响应增加 `is_simulated`**

`orders/views.py:1389-1399` 的 JsonResponse 改成：

```python
        ok, msg = _dispatch_single(plan, user)
        return JsonResponse({
            'success': ok,
            'action': 'dispatched' if ok else 'failed',
            'skid_no': skid_no,
            'sequence_no': plan.sequence_no,
            'program_no': plan.program_no,
            'product_name': plan.product_name,
            'is_simulated': plan.is_simulated,
            'progress': f'{plan.dispatched_count}/{plan.skid_count}',
            'message': msg,
        })
```

- [ ] **Step 5: 跑测试**

Run: `python manage.py test orders.tests.AutoDispatchSimulatedTest -v 2`
Expected: `OK`

- [ ] **Step 6: 跑全部测试**

Run: `python manage.py test orders -v 2`
Expected: 全部 PASS

- [ ] **Step 7: Commit**

```bash
git add orders/views.py orders/tests.py
git commit -m "feat(orders): tag simulated dispatches with [SIMULATED] feedback + flag"
```

---

## Task 7: `mapping_table_edit` 编辑即"转正" + 已生成的 SkidProductionPlan 不变

**Files:**
- Modify: `orders/views.py:800-820`（`mapping_table_edit`）
- Modify: `orders/tests.py`（追加 `MappingEditPromoteTest`）

- [ ] **Step 1: 写失败的测试**

在 `orders/tests.py` 末尾追加：

```python
class MappingEditPromoteTest(TestCase):
    """编辑模拟映射的工艺值 → mapping is_simulated=False；已生成的 SkidProductionPlan 不变"""

    def test_mapping_edit_clears_is_simulated(self):
        m = MappingTable.objects.create(
            product_code='SIM', vehicle_model='V', color='白',
            product_name='模拟', program_no='SIM-SIM', primer='SIM_PRIMER',
            base_coat='SIM_BASE', clear_coat='SIM_CLEAR', parts_per_skid=4,
            is_simulated=True,
        )
        url = reverse('orders:mapping_table_edit', args=[m.pk])
        resp = self.client.post(url, {
            'product_code': 'SIM',
            'vehicle_model': 'V',
            'color': '白',
            'product_name': '模拟',
            'program_no': 'P_REAL',          # 改成真实程序号
            'primer': 'SIM_PRIMER',          # 漆值仍是占位也算转正（任一字段非占位即转正）
            'base_coat': 'SIM_BASE',
            'clear_coat': 'SIM_CLEAR',
            'parts_per_skid': 4,
        })
        self.assertEqual(resp.status_code, 302)  # redirect 后视为成功
        m.refresh_from_db()
        self.assertFalse(m.is_simulated)

    def test_skid_plan_keeps_is_simulated_after_mapping_edit(self):
        m = MappingTable.objects.create(
            product_code='SIM', vehicle_model='V', color='白',
            product_name='模拟', program_no='SIM-SIM', primer='SIM_PRIMER',
            base_coat='SIM_BASE', clear_coat='SIM_CLEAR', parts_per_skid=4,
            is_simulated=True,
        )
        s = SkidProductionPlan.objects.create(
            source_spray_order=1, product_code='SIM', vehicle_model='V',
            product_name='模拟', color='白', planned_quantity=4, skid_count=1,
            parts_per_skid=4, program_no='SIM-SIM', primer='SIM_PRIMER',
            base_coat='SIM_BASE', clear_coat='SIM_CLEAR', batch_no='B',
            is_simulated=True,
        )
        url = reverse('orders:mapping_table_edit', args=[m.pk])
        self.client.post(url, {
            'product_code': 'SIM', 'vehicle_model': 'V', 'color': '白',
            'product_name': '模拟', 'program_no': 'P_REAL',
            'primer': 'P真', 'base_coat': 'B真', 'clear_coat': 'C真',
            'parts_per_skid': 4,
        })
        s.refresh_from_db()
        self.assertTrue(s.is_simulated, '已生成的 SkidProductionPlan 不应跟着转正')

    def test_mapping_edit_only_renaming_keeps_is_simulated(self):
        """只改 product_name，工艺四件套仍是 SIM 占位 → 仍是模拟"""
        m = MappingTable.objects.create(
            product_code='SIM', vehicle_model='V', color='白',
            product_name='模拟', program_no='SIM-SIM', primer='SIM_PRIMER',
            base_coat='SIM_BASE', clear_coat='SIM_CLEAR', parts_per_skid=4,
            is_simulated=True,
        )
        url = reverse('orders:mapping_table_edit', args=[m.pk])
        self.client.post(url, {
            'product_code': 'SIM', 'vehicle_model': 'V', 'color': '白',
            'product_name': '改名了',
            'program_no': 'SIM-SIM',          # 仍是占位
            'primer': 'SIM_PRIMER',
            'base_coat': 'SIM_BASE',
            'clear_coat': 'SIM_CLEAR',
            'parts_per_skid': 4,
        })
        m.refresh_from_db()
        self.assertTrue(m.is_simulated, '只改 product_name 不应转正')
```

- [ ] **Step 2: 运行测试看它失败**

Run: `python manage.py test orders.tests.MappingEditPromoteTest -v 2`
Expected: FAIL — `is_simulated` 没自动转正

- [ ] **Step 3: 修改 `mapping_table_edit`，加"转正"判断**

`orders/views.py:800-820`，把 form.save() 之后的代码块改成：

```python
def mapping_table_edit(request, pk):
    """编辑映射表记录（记录修改历史）"""
    mapping = get_object_or_404(MappingTable, pk=pk)
    if request.method == 'POST':
        original = {f: getattr(mapping, f) for f in MappingTableForm.Meta.fields}
        was_simulated = mapping.is_simulated
        form = MappingTableForm(request.POST, instance=mapping)
        if form.is_valid():
            with transaction.atomic():
                form.save()
                # "转正" 判断：四个工艺字段任一非空且非 SIM 占位 → 视为已补真值
                if was_simulated and _has_non_sim_value(mapping):
                    mapping.is_simulated = False
                    mapping.save(update_fields=['is_simulated', 'updated_at'])
                    _record_modification('mapping', mapping.pk, 'is_simulated',
                                         True, False, _current_user(request))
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
```

并在文件顶部辅助函数区（`_record_modification` 附近）加上：

```python
def _has_non_sim_value(mapping):
    """工艺四件套中任一字段非空且非 SIM 占位则视为已补真值"""
    sim = dj_settings.SIMULATED_MAPPING_DEFAULTS
    prefix = sim['program_no_prefix']
    pn = (mapping.program_no or '').strip()
    pr = (mapping.primer or '').strip()
    bc = (mapping.base_coat or '').strip()
    cc = (mapping.clear_coat or '').strip()
    if pn and not pn.startswith(prefix):
        return True
    if pr and pr != sim['primer']:
        return True
    if bc and bc != sim['base_coat']:
        return True
    if cc and cc != sim['clear_coat']:
        return True
    return False
```

- [ ] **Step 4: 跑测试**

Run: `python manage.py test orders.tests.MappingEditPromoteTest -v 2`
Expected: `OK` (3 tests)

- [ ] **Step 5: Commit**

```bash
git add orders/views.py orders/tests.py
git commit -m "feat(orders): auto-promote mapping is_simulated on user edit"
```

---

## Task 8: 映射表列表 UI（徽章 + 筛选 + 统计）

**Files:**
- Modify: `orders/views.py:765-782`（`mapping_table_list`）
- Modify: `templates/orders/mapping_table_list.html`

- [ ] **Step 1: 视图加 `simulated` 筛选参数 + 统计**

`orders/views.py:765-782` 改成：

```python
def mapping_table_list(request):
    """映射表列表"""
    search = request.GET.get('search', '')
    sim_filter = request.GET.get('simulated', '')  # 'sim' / 'real' / ''

    mappings = MappingTable.objects.all()
    if search:
        mappings = mappings.filter(
            Q(product_code__icontains=search) |
            Q(product_name__icontains=search) |
            Q(vehicle_model__icontains=search) |
            Q(color__icontains=search)
        )
    if sim_filter == 'sim':
        mappings = mappings.filter(is_simulated=True)
    elif sim_filter == 'real':
        mappings = mappings.filter(is_simulated=False)
    mappings = mappings.order_by('product_code')

    # 统计（基于不带 sim_filter 的全集，但保留 search 范围）
    base_qs = MappingTable.objects.all()
    if search:
        base_qs = base_qs.filter(
            Q(product_code__icontains=search) |
            Q(product_name__icontains=search) |
            Q(vehicle_model__icontains=search) |
            Q(color__icontains=search)
        )
    real_count = base_qs.filter(is_simulated=False).count()
    sim_count  = base_qs.filter(is_simulated=True).count()

    context = {
        'title': '映射表管理',
        'mappings': mappings,
        'search': search,
        'sim_filter': sim_filter,
        'real_count': real_count,
        'sim_count': sim_count,
    }
    return render(request, 'orders/mapping_table_list.html', context)
```

- [ ] **Step 2: 模板加徽章 + 筛选器 + 统计条**

`templates/orders/mapping_table_list.html` 全文替换为：

```html
{% extends 'base.html' %}

{% block content %}
<div class="d-flex justify-content-between align-items-center mb-3">
    <h4 class="mb-0"><i class="bi bi-table"></i> 映射表管理</h4>
    <div class="d-flex gap-2">
        <a href="{% url 'orders:import_mapping_table' %}" class="btn btn-success btn-sm">
            <i class="bi bi-upload"></i> 导入Excel
        </a>
        <a href="{% url 'orders:mapping_table_create' %}" class="btn btn-primary btn-sm">
            <i class="bi bi-plus"></i> 添加
        </a>
    </div>
</div>

<div class="card mb-3 {% if sim_count > 0 %}border-warning{% endif %}">
    <div class="card-body py-2">
        <form method="get" class="d-flex flex-wrap align-items-center gap-2">
            <div class="input-group input-group-sm" style="max-width:350px">
                <span class="input-group-text"><i class="bi bi-search"></i></span>
                <input type="text" name="search" class="form-control" placeholder="搜索产品编码/名称/车型/颜色" value="{{ search }}">
            </div>
            <select name="simulated" class="form-select form-select-sm" style="max-width:140px" onchange="this.form.submit()">
                <option value=""    {% if sim_filter == '' %}selected{% endif %}>全部</option>
                <option value="real"{% if sim_filter == 'real' %}selected{% endif %}>只看真实</option>
                <option value="sim" {% if sim_filter == 'sim' %}selected{% endif %}>只看模拟</option>
            </select>
            <button type="submit" class="btn btn-sm btn-outline-secondary">搜索</button>
            {% if search or sim_filter %}
                <a href="{% url 'orders:mapping_table_list' %}" class="btn btn-sm btn-outline-secondary">清除</a>
            {% endif %}
            <span class="ms-auto">
                真实 <span class="badge bg-secondary">{{ real_count }}</span>
                · 模拟 <span class="badge {% if sim_count > 0 %}bg-danger{% else %}bg-secondary{% endif %}">{{ sim_count }}</span>
            </span>
        </form>
    </div>
</div>

<div class="card">
    <div class="table-responsive">
        <table class="table table-hover mb-0">
            <thead class="table-light">
                <tr>
                    <th style="width:60px;" class="text-center">序号</th>
                    <th>产品编码</th>
                    <th>车型</th>
                    <th>产品名称</th>
                    <th>颜色</th>
                    <th>程序号</th>
                    <th>底漆</th>
                    <th>色漆</th>
                    <th>清漆</th>
                    <th>每橇件数</th>
                    <th>来源</th>
                    <th>操作</th>
                </tr>
            </thead>
            <tbody>
                {% for m in mappings %}
                <tr>
                    <td class="text-center text-muted">{{ forloop.counter }}</td>
                    <td><code>{{ m.product_code }}</code></td>
                    <td>{{ m.vehicle_model }}</td>
                    <td>{{ m.product_name }}</td>
                    <td>{{ m.color }}</td>
                    <td>
                        {% if m.is_simulated %}
                            <code style="background:#fff3cd; padding:2px 4px;">{{ m.program_no }}</code>
                        {% else %}
                            <code>{{ m.program_no }}</code>
                        {% endif %}
                    </td>
                    <td>{{ m.primer }}</td>
                    <td>{{ m.base_coat }}</td>
                    <td>{{ m.clear_coat }}</td>
                    <td>{{ m.parts_per_skid }}</td>
                    <td>
                        {% if m.is_simulated %}
                            <span class="badge bg-danger">模拟</span>
                        {% else %}
                            <span class="badge bg-secondary">真实</span>
                        {% endif %}
                    </td>
                    <td>
                        <div class="btn-group btn-group-sm">
                            <a href="{% url 'orders:mapping_table_edit' m.pk %}" class="btn btn-outline-primary"><i class="bi bi-pencil"></i></a>
                            <a href="{% url 'orders:mapping_table_delete' m.pk %}" class="btn btn-outline-danger"><i class="bi bi-trash"></i></a>
                        </div>
                    </td>
                </tr>
                {% empty %}
                <tr>
                    <td colspan="12" class="text-center text-muted py-5">
                        <i class="bi bi-inbox" style="font-size:2rem;"></i>
                        <p class="mt-2 mb-0">暂无映射记录</p>
                    </td>
                </tr>
                {% endfor %}
            </tbody>
        </table>
    </div>
</div>
{% endblock %}
```

- [ ] **Step 3: 启动 dev server，浏览器手测**

Run: `python manage.py runserver`
- 浏览器访问 `http://127.0.0.1:8000/mapping-table/`（具体路径以 `orders/urls.py` 为准）
- 检查：模拟行显示红色"模拟"徽章；筛选 `?simulated=sim` 只剩模拟；顶部统计显示数量

- [ ] **Step 4: Commit**

```bash
git add orders/views.py templates/orders/mapping_table_list.html
git commit -m "feat(orders): mapping list shows simulated badge + filter + stats"
```

---

## Task 9: 滑橇计划详情页 UI（行高亮 + 下发二次确认 + 顶部 banner）

**Files:**
- Modify: `orders/views.py:1050-1068`（`skid_production_plan_detail` 视图加 `simulated_count` 与 banner 标志）
- Modify: `templates/orders/skid_production_plan_detail.html`

- [ ] **Step 1: 先读现有模板了解结构（必读）**

```
Read: D:\workspace1\IssueThePlan\templates\orders\skid_production_plan_detail.html （全文 ~249 行）
```

定位三处改造点：
- 表格 `<table>` 起始位置（在它前面插 banner）
- 表格 `<tr>` 行模板（加 row class）
- 现有"下发"按钮（一般是 `<button>` 或 `<a>` 带文案"下发"）

- [ ] **Step 2: 视图侧补 simulated_count**

修改 `orders/views.py:1050-1068`，把 `stats` 字典补一个 `simulated`，并在 context 里露出：

```python
    stats = {
        'total': base_qs.count(),
        'pending': base_qs.filter(status='pending').count(),
        'partial': base_qs.filter(status='partial').count(),
        'completed': base_qs.filter(status='completed').count(),
        'failed': base_qs.filter(status='failed').count(),
        'simulated': base_qs.filter(is_simulated=True).count(),  # 新增
        'total_skid': agg['total_skid'] or 0,
        'total_dispatched': agg['total_dispatched'] or 0,
        'total_planned': agg['total_planned'] or 0,
    }
```

模板里就用 `{{ stats.simulated }}`，不必另起 context 项。

- [ ] **Step 3: 模板顶部插入 banner**

在 `<table>` 元素之前插入（一般在 stats 卡片之后、表格容器之前）：

```html
{% if stats.simulated > 0 %}
<div class="alert alert-warning d-flex align-items-center mb-3" role="alert">
  <i class="bi bi-exclamation-triangle-fill me-2"></i>
  <div>本批次共 <b>{{ stats.simulated }}</b> 行工艺为模拟数据，建议补全映射后重生成滑橇计划</div>
</div>
{% endif %}
```

- [ ] **Step 4: 表格行加高亮**

找到形如 `{% for plan in plans %}<tr>...{{ plan.sequence_no }}...</tr>{% endfor %}` 的循环。把 `<tr>` 起始标签改成：

```html
<tr class="{% if plan.is_simulated %}table-warning{% endif %}" {% if plan.is_simulated %}title="该行工艺为模拟数据"{% endif %}>
```

并在第一列单元格（一般是序号）改成：

```html
<td>{% if plan.is_simulated %}<i class="bi bi-exclamation-triangle text-danger me-1"></i>{% endif %}{{ plan.sequence_no }}</td>
```

- [ ] **Step 5: 改"下发"按钮 + 加全局 JS 处理器**

把现有"下发"按钮（搜索 `下发` 或 `dispatch_to_plc` 关键字）替换为：

```html
<button type="button"
        class="btn btn-sm {% if plan.is_simulated %}btn-warning{% else %}btn-primary{% endif %} dispatch-btn"
        data-plan-id="{{ plan.pk }}"
        data-simulated="{% if plan.is_simulated %}1{% else %}0{% endif %}">
  {% if plan.is_simulated %}下发(模拟){% else %}下发{% endif %}
</button>
```

注意：若现有按钮是 `<a href="...">` 走的不是 fetch（直接 POST 表单），保留原来表单/按钮结构都可以；选其中一种新写法替代旧的，**不要并存**。

在模板末尾（`{% endblock %}` 之前）追加：

```html
{% csrf_token %}
<script>
document.querySelectorAll('.dispatch-btn').forEach(btn => {
  btn.addEventListener('click', async () => {
    const planId = btn.dataset.planId;
    const csrf  = document.querySelector('[name=csrfmiddlewaretoken]').value;

    const post = (extra={}) => fetch("{% url 'orders:dispatch_to_plc' %}", {
      method: 'POST',
      headers: {
        'X-CSRFToken': csrf,
        'Content-Type': 'application/x-www-form-urlencoded',
      },
      body: new URLSearchParams({plan_id: planId, ...extra}).toString(),
    }).then(r => r.json());

    let resp = await post();
    if (!resp.success && resp.code === 'NEED_CONFIRM_SIMULATED') {
      if (!confirm('⚠️ 该滑橇计划是模拟数据，下发到 PLC 仅用于演示/调试，确认继续？')) return;
      resp = await post({confirm_simulated: '1'});
    }
    alert(resp.message || (resp.success ? '下发成功' : '下发失败'));
    if (resp.success) location.reload();
  });
});
</script>
```

- [ ] **Step 6: 浏览器手测**

Run: `python manage.py runserver`
- 进入有模拟行的批次详情页（先手动 SQL 或 admin 把某行 `is_simulated=True`）
- 看到顶部橙色 banner、模拟行整行黄底 + ⚠、按钮黄色显示"下发(模拟)"
- 点击 → 弹 confirm；取消则不下发；确认则下发后 alert 成功并刷新

- [ ] **Step 7: Commit**

```bash
git add orders/views.py templates/orders/skid_production_plan_detail.html
git commit -m "feat(orders): skid plan detail UI for simulated rows + dispatch confirm"
```

---

## Task 10: 现场显示屏 dashboard（水印 + 队列 ⚠）

**Files:**
- Modify: `orders/views.py:1456-1473`（`dashboard_state` 内的 `skid_to_dict` 闭包，加 `is_simulated`）
- Modify: `templates/orders/dashboard.html`

- [ ] **Step 1: 修改 `skid_to_dict` 闭包，露出 `is_simulated`**

`orders/views.py:1456-1473`：

```python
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
            'is_simulated': p.is_simulated,   # 新增这一行
        }
```

current 与 queue 都用这个闭包，自动都带上。

- [ ] **Step 2: 读现有 dashboard.html 模板（必读）**

```
Read: D:\workspace1\IssueThePlan\templates\orders\dashboard.html （~237 行）
```

定位：
- "当前正在处理"面板的容器元素（找 `current` / `当前` 关键字）
- 队列列表的循环（找 `queue` 关键字）
- 模板里现有的轮询 JS（找 `dashboard_state` 或 `setInterval` / `fetch`）

- [ ] **Step 3: 在"当前下发"面板上加水印元素 + CSS**

把当前下发面板最外层 `<div>` 加 `position-relative` 类（Bootstrap），并在面板里追加水印 span：

```html
<div class="... position-relative" id="current-panel">
  <!-- 既有内容不动 -->
  <span class="sim-watermark" id="sim-watermark" style="display:none;">模拟下发</span>
</div>
```

在 `{% block extra_css %}` 或模板顶部 `<style>` 段追加：

```html
<style>
  .sim-watermark {
    position: absolute;
    top: 50%; left: 50%;
    transform: translate(-50%, -50%) rotate(-15deg);
    font-size: 4rem;
    color: rgba(220, 53, 69, 0.35);
    pointer-events: none;
    font-weight: 800;
    letter-spacing: 0.5rem;
    z-index: 1;
  }
</style>
```

- [ ] **Step 4: 在轮询 JS 里更新水印 + 队列标记**

找到现有轮询 fetch（一般类似 `fetch('/dashboard-state/').then(r => r.json()).then(data => {...})`），在它的 `.then` 回调里加：

```js
// 当前面板水印
const wm = document.getElementById('sim-watermark');
if (wm) {
  wm.style.display = (data.current && data.current.is_simulated) ? 'block' : 'none';
}
```

队列循环渲染处（如 `data.queue.forEach(...)` 拼 HTML 字符串），在每行序号前根据 `item.is_simulated` 拼前缀：

```js
const mark = item.is_simulated ? '⚠ ' : '';
const rowHtml = `<tr><td>${mark}${item.sequence_no}</td>...</tr>`;
```

如果模板用的是另一种渲染方式（如 Vue / Alpine），按相同语义改：用 `is_simulated` 控制 ⚠ 显示。

- [ ] **Step 5: 浏览器手测**

Run: `python manage.py runserver`
- 用 Django shell 或 admin 创建一条 `is_simulated=True` 的 SkidProductionPlan 行
  ```bash
  python manage.py shell -c "
  from orders.models import SkidProductionPlan
  SkidProductionPlan.objects.create(
      source_spray_order=1, product_code='SIM', vehicle_model='V',
      product_name='Demo', color='白', planned_quantity=4, skid_count=1,
      parts_per_skid=4, program_no='SIM-DEMO', primer='SIM_PRIMER',
      base_coat='SIM_BASE', clear_coat='SIM_CLEAR', batch_no='B-SIM',
      is_simulated=True, dispatched_count=1, status='partial',
      skid_no='SK-DEMO',
  )
  "
  ```
- 访问 dashboard 页面（`/dashboard/`），观察队列里该行号前有 ⚠
- 让这一行变成"当前下发"（dispatch_time 设当前时间），观察"模拟下发"水印

- [ ] **Step 6: Commit**

```bash
git add orders/views.py templates/orders/dashboard.html
git commit -m "feat(orders): dashboard shows SIMULATED watermark + queue marks"
```

---

## Task 11: 全量回归 + 文档检查

**Files:**
- 无修改（仅验证）

- [ ] **Step 1: 跑全部测试**

Run: `python manage.py test orders -v 2`
Expected: 所有测试 PASS（应有约 8~9 条新测试 + 原 0 条）

- [ ] **Step 2: 在浏览器里走一遍手动验证清单（spec §8.2）**

按 spec §8.2 一条条勾：
- 导入缺映射 Excel → 生成滑橇计划 → 警告条文案 ✓
- 映射表管理页徽章 + 浅黄底色 + 顶部计数 ✓
- 滑橇计划详情页 "下发(模拟)" 二次确认 → ProductionRecord.plc_feedback 前缀 [SIMULATED] ✓
- dashboard "模拟下发"水印 + 队列 ⚠ ✓
- 编辑模拟映射工艺值 → 徽章变 "真实"；新滑橇计划 is_simulated=False；旧滑橇计划保持 ✓

- [ ] **Step 3: 检查 db.sqlite3 已被 0006 迁移影响**

Run: `python manage.py showmigrations orders`
Expected: `[X] 0006_simulated_mapping`

- [ ] **Step 4: 不需要额外 commit（前面任务都已 commit）**

---

## 自查回顾

- ✅ Spec §4 数据模型变更 → Task 1（字段）+ Task 2（迁移回填）
- ✅ Spec §5.1 _autofill_missing_mappings → Task 3
- ✅ Spec §5.2 _generate_skid_plans_for_queryset → Task 4
- ✅ Spec §5.3 dispatch_to_plc → Task 5
- ✅ Spec §5.4 auto_dispatch_tick → Task 6
- ✅ Spec §5.5 mapping_table_edit 转正 → Task 7
- ✅ Spec §5.6 数据迁移 → Task 2
- ✅ Spec §5.7 文案变更 → Task 4
- ✅ Spec §6.1 映射表 UI → Task 8
- ✅ Spec §6.2 滑橇计划详情 UI → Task 9
- ✅ Spec §6.3 dashboard UI → Task 10
- ✅ Spec §8.1 测试 1~8 → 各任务内 TDD 步骤已覆盖
- ✅ Spec §8.2 手动验证 → Task 11
