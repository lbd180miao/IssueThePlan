from django import forms
from .models import MappingTable, SkidProductionPlan


class MappingTableForm(forms.ModelForm):
    """映射表表单"""

    class Meta:
        model = MappingTable
        fields = ['product_code', 'vehicle_model', 'product_name', 'color',
                  'program_no', 'primer', 'base_coat', 'clear_coat', 'parts_per_skid']
        widgets = {
            'product_code': forms.TextInput(attrs={'class': 'form-control'}),
            'vehicle_model': forms.TextInput(attrs={'class': 'form-control'}),
            'product_name': forms.TextInput(attrs={'class': 'form-control'}),
            'color': forms.TextInput(attrs={'class': 'form-control'}),
            'program_no': forms.TextInput(attrs={'class': 'form-control'}),
            'primer': forms.TextInput(attrs={'class': 'form-control'}),
            'base_coat': forms.TextInput(attrs={'class': 'form-control'}),
            'clear_coat': forms.TextInput(attrs={'class': 'form-control'}),
            'parts_per_skid': forms.NumberInput(attrs={'class': 'form-control'}),
        }
        labels = {
            'product_code': '产品编码',
            'vehicle_model': '车型',
            'product_name': '产品名称',
            'color': '颜色',
            'program_no': '程序号',
            'primer': '底漆',
            'base_coat': '色漆',
            'clear_coat': '清漆',
            'parts_per_skid': '每橇挂件数',
        }

    def clean(self):
        cleaned_data = super().clean()
        product_code = cleaned_data.get('product_code')
        vehicle_model = cleaned_data.get('vehicle_model')
        color = cleaned_data.get('color')

        # 检查唯一性
        instance = self.instance
        qs = MappingTable.objects.filter(
            product_code=product_code,
            vehicle_model=vehicle_model,
            color=color
        )
        if instance.pk:
            qs = qs.exclude(pk=instance.pk)
        if qs.exists():
            raise forms.ValidationError('该产品编码、车型和颜色的组合已存在')

        return cleaned_data


class SkidProductionPlanForm(forms.ModelForm):
    """滑橇级计划行表单（详情页 增/改 用）"""

    class Meta:
        model = SkidProductionPlan
        fields = [
            'source_spray_order', 'product_code', 'vehicle_model', 'product_name',
            'color', 'planned_quantity', 'skid_count', 'parts_per_skid',
            'program_no', 'primer', 'base_coat', 'clear_coat',
        ]
        widgets = {
            'source_spray_order': forms.NumberInput(attrs={'class': 'form-control'}),
            'product_code': forms.TextInput(attrs={'class': 'form-control'}),
            'vehicle_model': forms.TextInput(attrs={'class': 'form-control'}),
            'product_name': forms.TextInput(attrs={'class': 'form-control'}),
            'color': forms.TextInput(attrs={'class': 'form-control'}),
            'planned_quantity': forms.NumberInput(attrs={'class': 'form-control', 'min': 0}),
            'skid_count': forms.NumberInput(attrs={'class': 'form-control', 'min': 1}),
            'parts_per_skid': forms.NumberInput(attrs={'class': 'form-control', 'min': 0}),
            'program_no': forms.TextInput(attrs={'class': 'form-control'}),
            'primer': forms.TextInput(attrs={'class': 'form-control'}),
            'base_coat': forms.TextInput(attrs={'class': 'form-control'}),
            'clear_coat': forms.TextInput(attrs={'class': 'form-control'}),
        }
        labels = {
            'source_spray_order': '来源喷涂顺序',
            'product_code': '产品编码',
            'vehicle_model': '车型',
            'product_name': '产品名称',
            'color': '颜色',
            'planned_quantity': '计划数量',
            'skid_count': '本行总橇数',
            'parts_per_skid': '每橇件数',
            'program_no': '程序号',
            'primer': '底漆',
            'base_coat': '色漆',
            'clear_coat': '清漆',
        }

    def clean_skid_count(self):
        n = self.cleaned_data.get('skid_count') or 0
        if n < 1:
            raise forms.ValidationError('总橇数必须 ≥ 1')
        # 改小不能小于已下发数（避免数据矛盾）
        if self.instance.pk and self.instance.dispatched_count > n:
            raise forms.ValidationError(
                f'已下发{self.instance.dispatched_count}橇，总橇数不能小于该值'
            )
        return n
