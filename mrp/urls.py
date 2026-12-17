from django.urls import path

from . import views, views_assembly
from .models import MrpPlan

app_name = "mrp"

# 구매 MRP는 /mrp/ (이름 plan_*), 생산 MRP는 /mrp/production/ (이름 prod_*),
# 생산오더번호 MRP는 /mrp/production-orders/ (이름 word_*), 자동 발주 제안은 /mrp/auto/ (auto_*). 같은 화면을 kind로 나눠 씀
ROUTES = [
    ("", views.plan_list, "list"),
    ("new/", views.plan_create, "create"),
    ("<int:pk>/", views.plan_detail, "detail"),
    ("<int:pk>/edit/", views.plan_edit, "edit"),
    ("<int:pk>/recalc/", views.plan_recalc, "recalc"),
    ("<int:pk>/draft/", views.plan_save_draft, "save_draft"),
    ("<int:pk>/status/", views.plan_status, "status"),
    ("<int:pk>/request/", views.plan_request, "request"),
    ("<int:pk>/decide/", views.plan_decide, "decide"),
    ("<int:pk>/withdraw/", views.plan_withdraw, "withdraw"),
    ("<int:pk>/delete/", views.plan_delete, "delete"),
    ("<int:pk>/excel/", views.plan_export, "export"),
    ("<int:pk>/buy-list/", views.plan_order_list, "order_list"),
]

urlpatterns = [
    path("items/", views.item_lookup, name="item_lookup"),
    path("upload-form/", views.upload_template, name="upload_template"),
    path("production-orders/lookup/", views.order_lookup, name="word_lookup"),
    path("assembly/", views_assembly.assembly_list, name="asm_list"),
    path("assembly/priority/", views_assembly.assembly_priority, name="asm_priority"),
    path("assembly/kinds/", views_assembly.kind_list, name="asm_kinds"),
    path("assembly/kinds/excel/", views_assembly.kind_export, name="asm_kinds_export"),
    path("assembly/exclude/", views_assembly.assembly_exclude, name="asm_exclude"),
    path("assembly/priority/clear/", views_assembly.assembly_priority_clear, name="asm_priority_clear"),
    path("production-orders/upload-form/", views.upload_template, {"kind": MrpPlan.Kind.ORDER}, name="word_upload_template"),
]
for base, name_prefix, kind in [("", "plan_", MrpPlan.Kind.PURCHASE), ("production/", "prod_", MrpPlan.Kind.PRODUCTION),
                                ("production-orders/", "word_", MrpPlan.Kind.ORDER), ("auto/", "auto_", MrpPlan.Kind.AUTO)]:
    urlpatterns += [path(base + route, view, {"kind": kind}, name=name_prefix + name) for route, view, name in ROUTES]
