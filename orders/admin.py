from django.contrib import admin
from .models import ProductionPlan, MappingTable, SkidProductionPlan, ProductionRecord


@admin.register(ProductionPlan)
class ProductionPlanAdmin(admin.ModelAdmin):
    list_display = ['batch_no', 'spray_order', 'product_code', 'vehicle_model',
                    'product_name', 'color', 'planned_quantity', 'skid_count', 'status', 'created_at']
    list_filter = ['batch_no', 'status', 'vehicle_model', 'color']
    search_fields = ['product_code', 'product_name', 'vehicle_model', 'batch_no']
    list_editable = ['status']
    ordering = ['-created_at', 'spray_order']
    list_per_page = 50


@admin.register(MappingTable)
class MappingTableAdmin(admin.ModelAdmin):
    list_display = ['product_code', 'vehicle_model', 'product_name', 'color',
                    'program_no', 'primer', 'base_coat', 'clear_coat', 'parts_per_skid']
    list_filter = ['vehicle_model', 'color']
    search_fields = ['product_code', 'product_name', 'vehicle_model']
    ordering = ['product_code']
    list_per_page = 50


@admin.register(SkidProductionPlan)
class SkidProductionPlanAdmin(admin.ModelAdmin):
    list_display = ['sequence_no', 'source_spray_order', 'product_code',
                    'product_name', 'color', 'planned_quantity', 'skid_count',
                    'dispatched_count', 'program_no', 'status', 'batch_no']
    list_filter = ['status', 'batch_no']
    search_fields = ['skid_no', 'product_code', 'product_name']
    list_editable = ['status']
    ordering = ['sequence_no']
    list_per_page = 100


@admin.register(ProductionRecord)
class ProductionRecordAdmin(admin.ModelAdmin):
    list_display = ['batch_no', 'skid_no', 'product_name', 'program_no',
                    'dispatch_time', 'plc_result']
    list_filter = ['plc_result', 'dispatch_time']
    search_fields = ['batch_no', 'skid_no', 'product_code', 'product_name']
    ordering = ['-dispatch_time']
    list_per_page = 50
    date_hierarchy = 'dispatch_time'
