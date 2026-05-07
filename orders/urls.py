from django.urls import path
from . import views, api

app_name = 'orders'

urlpatterns = [
    path('', views.index, name='index'),

    # 生产计划
    path('production-plan/', views.production_plan_list, name='production_plan_list'),
    path('production-plan/import/', views.import_production_plan, name='import_production_plan'),
    path('production-plan/template/', views.download_plan_template, name='download_plan_template'),
    path('production-plan/edit/<int:pk>/', views.edit_production_plan, name='edit_production_plan'),
    path('production-plan/delete/<int:pk>/', views.delete_production_plan, name='delete_production_plan'),
    path('production-plan/delete-batch/<str:batch_no>/', views.delete_batch_plans, name='delete_batch_plans'),
    path('production-plan/batch/<str:batch_no>/', views.production_plan_detail, name='production_plan_detail'),

    # 映射表
    path('mapping/', views.mapping_table_list, name='mapping_table_list'),
    path('mapping/create/', views.mapping_table_create, name='mapping_table_create'),
    path('mapping/edit/<int:pk>/', views.mapping_table_edit, name='mapping_table_edit'),
    path('mapping/delete/<int:pk>/', views.mapping_table_delete, name='mapping_table_delete'),
    path('mapping/import/', views.import_mapping_table, name='import_mapping_table'),
    path('mapping/template/', views.download_mapping_template, name='download_mapping_template'),

    # 滑橇级计划
    path('skid-plan/', views.skid_production_plan_list, name='skid_production_plan_list'),
    path('skid-plan/batch/<str:batch_no>/', views.skid_production_plan_detail, name='skid_production_plan_detail'),
    path('skid-plan/batch/<str:batch_no>/create/', views.skid_plan_create, name='skid_plan_create'),
    path('skid-plan/edit/<int:pk>/', views.skid_plan_edit, name='skid_plan_edit'),
    path('skid-plan/delete/<int:pk>/', views.skid_plan_delete, name='skid_plan_delete'),
    path('skid-plan/delete-batch/<str:batch_no>/', views.delete_batch_skid_plans, name='delete_batch_skid_plans'),
    path('skid-plan/generate/', views.generate_skid_plans, name='generate_skid_plans'),
    path('skid-plan/bind/', views.bind_skid_no, name='bind_skid_no'),
    path('skid-plan/dispatch/', views.dispatch_to_plc, name='dispatch_to_plc'),
    path('skid-plan/read-skid/', views.read_plc_skid_no, name='read_plc_skid_no'),
    path('skid-plan/auto-tick/', views.auto_dispatch_tick, name='auto_dispatch_tick'),
    path('skid-plan/clear/', views.clear_skid_plans, name='clear_skid_plans'),

    # 显示屏
    path('dashboard/', views.dashboard, name='dashboard'),
    path('dashboard/state/', views.dashboard_state, name='dashboard_state'),

    # 生产记录与修改追溯
    path('records/', views.production_record_list, name='production_record_list'),
    path('modifications/', views.modification_list, name='modification_list'),

    # PLC测试
    path('plc-test/', views.plc_test, name='plc_test'),

    # ========== 上位机 REST API (预留) ==========
    path('api/plans/', api.api_plans, name='api_plans'),
    path('api/skid-plans/', api.api_skid_plans, name='api_skid_plans'),
    path('api/skid-plans/<int:pk>/dispatch/', api.api_dispatch_skid, name='api_dispatch_skid'),
    path('api/records/', api.api_records, name='api_records'),
    path('api/plc/status/', api.api_plc_status, name='api_plc_status'),
    path('api/plc/tick/', api.api_plc_tick, name='api_plc_tick'),
    path('api/scanner/push/', api.api_scanner_push, name='api_scanner_push'),
]
