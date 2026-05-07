"""
把 settings.EMPTY_SKID_TEMPLATES 里的空橇/粘尘撬等保留行写进 mapping_table。
后续生产计划遇到空橇族时不再走特殊分支，统一通过映射表查到这些保留行。

用法：
    python manage.py seed_empty_skid_mappings
"""
from django.core.management.base import BaseCommand
from django.conf import settings

from orders.models import MappingTable


class Command(BaseCommand):
    help = '播种空橇 / 粘尘撬等保留映射记录到 mapping_table'

    def handle(self, *args, **options):
        templates = getattr(settings, 'EMPTY_SKID_TEMPLATES', {})
        if not templates:
            self.stdout.write(self.style.WARNING('settings.EMPTY_SKID_TEMPLATES 为空，无事可做'))
            return

        created, updated = 0, 0
        for vehicle_model, tpl in templates.items():
            obj, is_new = MappingTable.objects.update_or_create(
                product_code=tpl['product_code'],
                vehicle_model=vehicle_model,
                color='-',  # 保留行无颜色，用 '-' 占位（满足 unique_together）
                defaults={
                    'product_name': vehicle_model,
                    'program_no': tpl['program_no'],
                    'primer': tpl['primer'],
                    'base_coat': tpl['base_coat'],
                    'clear_coat': tpl['clear_coat'],
                    'parts_per_skid': 0,  # 0 表示空橇，下游识别后跳过 数量/橇数 计算
                },
            )
            if is_new:
                created += 1
                self.stdout.write(self.style.SUCCESS(
                    f'  + 新增: {vehicle_model} -> program_no={tpl["program_no"]}'
                ))
            else:
                updated += 1
                self.stdout.write(
                    f'  ~ 更新: {vehicle_model} -> program_no={tpl["program_no"]}'
                )

        self.stdout.write(self.style.SUCCESS(
            f'完成：新增 {created} 条，更新 {updated} 条保留映射记录'
        ))
