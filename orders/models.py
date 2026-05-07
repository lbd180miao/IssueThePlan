from django.db import models


class PlanBatch(models.Model):
    """生产计划批次 - 一次 Excel 导入对应一条记录，含表头/页脚元数据。

    与 ProductionPlan 通过 batch_no 字符串关联（非 FK，沿用既有约定，
    避免破坏滑橇生成 / 删除批次等已有逻辑）。
    """
    batch_no = models.CharField(max_length=50, primary_key=True, verbose_name='批次号')
    title = models.CharField(max_length=200, blank=True, default='', verbose_name='标题')
    file_name = models.CharField(max_length=255, blank=True, default='', verbose_name='文件名')
    editor = models.CharField(max_length=50, blank=True, default='', verbose_name='编制')
    approver = models.CharField(max_length=50, blank=True, default='', verbose_name='批准')
    cc = models.CharField(max_length=200, blank=True, default='', verbose_name='抄送')
    production_time_remark = models.CharField(max_length=200, blank=True, default='', verbose_name='生产时间备注')
    approval_remark = models.TextField(blank=True, default='', verbose_name='审批路径备注')
    doc_no = models.CharField(max_length=100, blank=True, default='', verbose_name='编号')
    version = models.CharField(max_length=20, blank=True, default='', verbose_name='版本号')
    identifier = models.CharField(max_length=100, blank=True, default='', verbose_name='识别号')
    imported_at = models.DateTimeField(auto_now_add=True, verbose_name='导入时间', db_index=True)

    class Meta:
        db_table = 'plan_batch'
        verbose_name = '生产计划批次'
        verbose_name_plural = '生产计划批次'
        ordering = ['-imported_at']

    def __str__(self):
        return f'{self.batch_no} - {self.title or self.file_name}'


class ProductionPlan(models.Model):
    """生产计划表 - 从Excel导入

    状态流转（符合技术方案"计划状态修改规则"）：
      pending(未下发) -> bound(已生成滑橇队列) -> dispatched(已下发)
      -> in_production(生产中) -> completed(已完成) / failed(下发失败)
    """
    STATUS_CHOICES = [
        ('pending', '未下发'),
        ('bound', '待下发'),
        ('dispatched', '已下发'),
        ('in_production', '生产中'),
        ('failed', '下发失败'),
        ('completed', '已完成'),
    ]

    batch_no = models.CharField(max_length=50, verbose_name='批次号', default='', db_index=True)
    spray_order = models.IntegerField(verbose_name='喷涂顺序', db_index=True)
    line = models.CharField(max_length=50, blank=True, null=True, verbose_name='线体')
    product_code = models.CharField(max_length=50, verbose_name='产品编码', db_index=True)
    vehicle_model = models.CharField(max_length=50, verbose_name='车型')
    product_name = models.CharField(max_length=200, verbose_name='产品名称')
    color = models.CharField(max_length=50, verbose_name='颜色')
    remark = models.TextField(blank=True, null=True, verbose_name='备注')
    planned_quantity = models.IntegerField(verbose_name='计划数量(个/根)')
    production_time = models.FloatField(blank=True, null=True, verbose_name='生产时间/h')
    beat = models.IntegerField(blank=True, null=True, verbose_name='节拍(秒)')
    equipment_availability = models.CharField(max_length=20, blank=True, null=True, verbose_name='设备可动率')
    color_change_time = models.FloatField(blank=True, null=True, verbose_name='换色/人机切换用时(分)')
    skid_count = models.IntegerField(verbose_name='橇数')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', verbose_name='状态', db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'production_plan'
        verbose_name = '生产计划'
        verbose_name_plural = '生产计划'
        ordering = ['batch_no', 'spray_order']
        indexes = [
            models.Index(fields=['batch_no', 'spray_order'], name='idx_plan_batch_order'),
            models.Index(fields=['status', 'batch_no'], name='idx_plan_status_batch'),
        ]

    def __str__(self):
        return f'{self.batch_no}-{self.spray_order}-{self.product_name}'

    @property
    def is_empty_skid(self):
        """判断是否为空橇族计划（含空橇/粘尘撬/净化橇等）"""
        from django.conf import settings as dj_settings
        code = (self.product_code or '').strip()
        vmodel = (self.vehicle_model or '').strip()
        templates = getattr(dj_settings, 'EMPTY_SKID_TEMPLATES', {})
        reserved_codes = {tpl['product_code'] for tpl in templates.values()}
        return (
            code in (reserved_codes | {'', '--', '——', '—', '-'})
            or vmodel in templates.keys()
            or vmodel in ('空撬', '粘尘橇')  # 错别字兼容
        )

    def can_modify(self):
        """计划当前状态是否允许修改（按技术方案规则）"""
        return self.status in ('pending', 'bound')


class MappingTable(models.Model):
    """映射表 - 产品喷涂工艺库"""
    product_code = models.CharField(max_length=50, verbose_name='产品编码', db_index=True)
    vehicle_model = models.CharField(max_length=50, verbose_name='车型')
    product_name = models.CharField(max_length=200, verbose_name='产品名称')
    color = models.CharField(max_length=50, verbose_name='颜色')
    program_no = models.CharField(max_length=50, verbose_name='程序号')
    primer = models.CharField(max_length=50, verbose_name='底漆')
    base_coat = models.CharField(max_length=50, verbose_name='色漆')
    clear_coat = models.CharField(max_length=50, verbose_name='清漆')
    parts_per_skid = models.IntegerField(verbose_name='每橇挂件数')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'mapping_table'
        verbose_name = '映射表'
        verbose_name_plural = '映射表'
        unique_together = [['product_code', 'vehicle_model', 'color']]

    def __str__(self):
        return f'{self.product_code}-{self.vehicle_model}-{self.color}'


class SkidProductionPlan(models.Model):
    """滑橇级生产计划 - 1:1 镜像 ProductionPlan，叠加映射表工艺信息

    一行 = 一行生产计划的滑橇任务，含本行总橇数和已下发计数。
    每物理橇下发一次 → dispatched_count+1 + 记一条 ProductionRecord。
    """
    STATUS_CHOICES = [
        ('pending', '未开始'),
        ('partial', '部分下发'),
        ('completed', '已完成'),
        ('failed', '下发失败'),
    ]

    sequence_no = models.AutoField(primary_key=True, verbose_name='序号')
    skid_no = models.CharField(max_length=50, blank=True, null=True, verbose_name='最近滑橇号', db_index=True)
    source_spray_order = models.IntegerField(verbose_name='来源喷涂顺序')
    product_code = models.CharField(max_length=50, verbose_name='产品编码')
    vehicle_model = models.CharField(max_length=50, verbose_name='车型')
    product_name = models.CharField(max_length=200, verbose_name='产品名称')
    color = models.CharField(max_length=50, verbose_name='颜色')
    planned_quantity = models.IntegerField(default=0, verbose_name='计划数量(个/根)')
    skid_count = models.IntegerField(default=0, verbose_name='本行总橇数')
    parts_per_skid = models.IntegerField(default=0, verbose_name='每橇件数')
    dispatched_count = models.IntegerField(default=0, verbose_name='已下发橇数')
    program_no = models.CharField(max_length=50, blank=True, default='', verbose_name='程序号')
    primer = models.CharField(max_length=50, blank=True, default='0', verbose_name='底漆')
    base_coat = models.CharField(max_length=50, blank=True, default='0', verbose_name='色漆')
    clear_coat = models.CharField(max_length=50, blank=True, default='0', verbose_name='清漆')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', verbose_name='状态', db_index=True)
    batch_no = models.CharField(max_length=50, verbose_name='批次号', db_index=True)
    dispatch_time = models.DateTimeField(blank=True, null=True, verbose_name='最近下发时间')
    dispatch_user = models.CharField(max_length=50, blank=True, null=True, verbose_name='最近下发人')
    dispatch_result = models.TextField(blank=True, null=True, verbose_name='最近下发结果')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'skid_production_plan'
        verbose_name = '滑橇级生产计划'
        verbose_name_plural = '滑橇级生产计划'
        ordering = ['sequence_no']
        indexes = [
            models.Index(fields=['status', 'batch_no'], name='idx_skid_status_batch'),
        ]

    def __str__(self):
        return f'{self.sequence_no}-{self.product_name}({self.dispatched_count}/{self.skid_count})'

    @property
    def progress_percent(self):
        if self.skid_count <= 0:
            return 0
        return min(100, int(self.dispatched_count * 100 / self.skid_count))

    @property
    def remaining(self):
        return max(0, self.skid_count - self.dispatched_count)


class ProductionRecord(models.Model):
    """生产记录追溯"""
    batch_no = models.CharField(max_length=50, verbose_name='批次号', db_index=True)
    skid_no = models.CharField(max_length=50, verbose_name='滑橇号', db_index=True)
    product_code = models.CharField(max_length=50, verbose_name='产品编码')
    product_name = models.CharField(max_length=200, verbose_name='产品名称')
    program_no = models.CharField(max_length=50, verbose_name='程序号')
    primer = models.CharField(max_length=50, verbose_name='底漆')
    base_coat = models.CharField(max_length=50, verbose_name='色漆')
    clear_coat = models.CharField(max_length=50, verbose_name='清漆')
    dispatch_time = models.DateTimeField(verbose_name='下发时间', db_index=True)
    dispatch_user = models.CharField(max_length=50, blank=True, null=True, verbose_name='下发人')
    plc_result = models.CharField(max_length=20, verbose_name='PLC写入结果')
    plc_feedback = models.TextField(blank=True, null=True, verbose_name='PLC反馈')
    production_status = models.CharField(max_length=20, default='completed', verbose_name='生产状态')
    error_message = models.TextField(blank=True, null=True, verbose_name='异常信息')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')

    class Meta:
        db_table = 'production_record'
        verbose_name = '生产记录'
        verbose_name_plural = '生产记录'
        ordering = ['-dispatch_time']
        # 现场要求半年到一年可查，批次+时间联合索引加速历史查询
        indexes = [
            models.Index(fields=['-dispatch_time'], name='idx_rec_dispatch_time'),
            models.Index(fields=['batch_no', '-dispatch_time'], name='idx_rec_batch_time'),
        ]

    def __str__(self):
        return f'{self.batch_no}-{self.skid_no}-{self.product_name}'


class PLCConfig(models.Model):
    """PLC 连接配置 + 点位地址表（单例，用户在前端编辑后持久化到 DB）。

    永远使用 id=1。读取时请走 ``PLCConfig.get_solo()``，
    自动用 settings.PLC_CONFIG / PLCCommunicator.DEFAULT_ADDRESS_CONFIG 兜底。
    """
    SINGLETON_ID = 1

    id = models.PositiveIntegerField(primary_key=True, default=SINGLETON_ID)
    ip = models.CharField(max_length=64, default='192.168.0.1', verbose_name='PLC IP')
    rack = models.IntegerField(default=0, verbose_name='机架')
    slot = models.IntegerField(default=1, verbose_name='插槽')
    port = models.IntegerField(default=102, verbose_name='端口')
    address_config = models.JSONField(default=dict, blank=True, verbose_name='点位地址表')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'plc_config'
        verbose_name = 'PLC配置'
        verbose_name_plural = 'PLC配置'

    def __str__(self):
        return f'PLC@{self.ip}:{self.port} (rack={self.rack}, slot={self.slot})'

    @classmethod
    def get_solo(cls):
        """获取单例，不存在则用 settings + 默认点位表初始化"""
        from django.conf import settings as dj_settings
        from .plc_comm import PLCCommunicator

        cfg = getattr(dj_settings, 'PLC_CONFIG', {}) or {}
        obj, _ = cls.objects.get_or_create(
            id=cls.SINGLETON_ID,
            defaults={
                'ip': cfg.get('IP', '192.168.0.1'),
                'rack': cfg.get('RACK', 0),
                'slot': cfg.get('SLOT', 1),
                'port': cfg.get('PORT', 102),
                'address_config': PLCCommunicator.DEFAULT_ADDRESS_CONFIG,
            },
        )
        # 兼容旧记录：address_config 为空时回填默认值
        if not obj.address_config:
            obj.address_config = PLCCommunicator.DEFAULT_ADDRESS_CONFIG
            obj.save(update_fields=['address_config'])
        return obj


class PlanModification(models.Model):
    """
    生产计划修改记录 - 追溯字段
    技术方案要求：系统记录计划修改人、修改时间、修改前后内容。
    """
    TARGET_CHOICES = [
        ('production_plan', '生产计划'),
        ('skid_plan', '滑橇级计划'),
        ('mapping', '映射表'),
    ]

    target_type = models.CharField(max_length=30, choices=TARGET_CHOICES, verbose_name='对象类型')
    target_id = models.CharField(max_length=50, verbose_name='对象ID')
    field_name = models.CharField(max_length=50, verbose_name='字段名')
    old_value = models.TextField(blank=True, null=True, verbose_name='修改前')
    new_value = models.TextField(blank=True, null=True, verbose_name='修改后')
    modifier = models.CharField(max_length=50, blank=True, null=True, verbose_name='修改人')
    modified_at = models.DateTimeField(auto_now_add=True, verbose_name='修改时间', db_index=True)
    remark = models.TextField(blank=True, null=True, verbose_name='备注')

    class Meta:
        db_table = 'plan_modification'
        verbose_name = '计划修改记录'
        verbose_name_plural = '计划修改记录'
        ordering = ['-modified_at']
        indexes = [
            models.Index(fields=['target_type', 'target_id'], name='idx_mod_target'),
        ]

    def __str__(self):
        return f'{self.get_target_type_display()}#{self.target_id} {self.field_name}'
