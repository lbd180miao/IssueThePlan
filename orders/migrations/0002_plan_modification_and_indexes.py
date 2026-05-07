"""
新增：
1. PlanModification 模型 - 计划修改追溯
2. SkidProductionPlan.dispatch_user 字段
3. ProductionPlan.status 增加 in_production 选项
4. 多处 db_index / 联合索引，满足"半年到一年可查"性能要求
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0001_initial'),
    ]

    operations = [
        # 1. 生产计划：新增 in_production 状态 + 索引
        migrations.AlterField(
            model_name='productionplan',
            name='batch_no',
            field=models.CharField(db_index=True, default='', max_length=50, verbose_name='批次号'),
        ),
        migrations.AlterField(
            model_name='productionplan',
            name='spray_order',
            field=models.IntegerField(db_index=True, verbose_name='喷涂顺序'),
        ),
        migrations.AlterField(
            model_name='productionplan',
            name='product_code',
            field=models.CharField(db_index=True, max_length=50, verbose_name='产品编码'),
        ),
        migrations.AlterField(
            model_name='productionplan',
            name='status',
            field=models.CharField(
                choices=[
                    ('pending', '未下发'),
                    ('bound', '待下发'),
                    ('dispatched', '已下发'),
                    ('in_production', '生产中'),
                    ('failed', '下发失败'),
                    ('completed', '已完成'),
                ],
                db_index=True,
                default='pending',
                max_length=20,
                verbose_name='状态',
            ),
        ),
        migrations.AddIndex(
            model_name='productionplan',
            index=models.Index(fields=['batch_no', 'spray_order'], name='idx_plan_batch_order'),
        ),
        migrations.AddIndex(
            model_name='productionplan',
            index=models.Index(fields=['status', 'batch_no'], name='idx_plan_status_batch'),
        ),

        # 2. 映射表
        migrations.AlterField(
            model_name='mappingtable',
            name='product_code',
            field=models.CharField(db_index=True, max_length=50, verbose_name='产品编码'),
        ),

        # 3. 滑橇级计划
        migrations.AlterField(
            model_name='skidproductionplan',
            name='batch_no',
            field=models.CharField(db_index=True, max_length=50, verbose_name='批次号'),
        ),
        migrations.AlterField(
            model_name='skidproductionplan',
            name='skid_no',
            field=models.CharField(blank=True, db_index=True, max_length=50, null=True, verbose_name='滑橇号'),
        ),
        migrations.AlterField(
            model_name='skidproductionplan',
            name='status',
            field=models.CharField(
                choices=[
                    ('pending_bind', '待绑定'),
                    ('bound', '已绑定'),
                    ('dispatched', '已下发'),
                    ('failed', '下发失败'),
                    ('completed', '已完成'),
                ],
                db_index=True,
                default='pending_bind',
                max_length=20,
                verbose_name='状态',
            ),
        ),
        migrations.AddField(
            model_name='skidproductionplan',
            name='dispatch_user',
            field=models.CharField(blank=True, max_length=50, null=True, verbose_name='下发人'),
        ),
        migrations.AddIndex(
            model_name='skidproductionplan',
            index=models.Index(fields=['status', 'batch_no'], name='idx_skid_status_batch'),
        ),

        # 4. 生产记录索引
        migrations.AlterField(
            model_name='productionrecord',
            name='batch_no',
            field=models.CharField(db_index=True, max_length=50, verbose_name='批次号'),
        ),
        migrations.AlterField(
            model_name='productionrecord',
            name='skid_no',
            field=models.CharField(db_index=True, max_length=50, verbose_name='滑橇号'),
        ),
        migrations.AlterField(
            model_name='productionrecord',
            name='dispatch_time',
            field=models.DateTimeField(db_index=True, verbose_name='下发时间'),
        ),
        migrations.AddIndex(
            model_name='productionrecord',
            index=models.Index(fields=['-dispatch_time'], name='idx_rec_dispatch_time'),
        ),
        migrations.AddIndex(
            model_name='productionrecord',
            index=models.Index(fields=['batch_no', '-dispatch_time'], name='idx_rec_batch_time'),
        ),

        # 5. 计划修改记录模型
        migrations.CreateModel(
            name='PlanModification',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('target_type', models.CharField(
                    choices=[
                        ('production_plan', '生产计划'),
                        ('skid_plan', '滑橇级计划'),
                        ('mapping', '映射表'),
                    ],
                    max_length=30,
                    verbose_name='对象类型',
                )),
                ('target_id', models.CharField(max_length=50, verbose_name='对象ID')),
                ('field_name', models.CharField(max_length=50, verbose_name='字段名')),
                ('old_value', models.TextField(blank=True, null=True, verbose_name='修改前')),
                ('new_value', models.TextField(blank=True, null=True, verbose_name='修改后')),
                ('modifier', models.CharField(blank=True, max_length=50, null=True, verbose_name='修改人')),
                ('modified_at', models.DateTimeField(auto_now_add=True, db_index=True, verbose_name='修改时间')),
                ('remark', models.TextField(blank=True, null=True, verbose_name='备注')),
            ],
            options={
                'verbose_name': '计划修改记录',
                'verbose_name_plural': '计划修改记录',
                'db_table': 'plan_modification',
                'ordering': ['-modified_at'],
            },
        ),
        migrations.AddIndex(
            model_name='planmodification',
            index=models.Index(fields=['target_type', 'target_id'], name='idx_mod_target'),
        ),
    ]
