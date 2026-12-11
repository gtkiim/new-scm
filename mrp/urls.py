from django.urls import path

from . import views
from .models import MrpPlan

app_name = "mrp"

# 구매 MRP는 /mrp/ (이름 plan_*), 생산 MRP는 /mrp/production/ (이름 prod_*). 같은 화면을 kind로 나눠 씀
ROUTES = [
    ("", views.plan_list, "list"),
    ("new/", views.plan_create, "create"),
    ("<int:pk>/", views.plan_detail, "detail"),
    ("<int:pk>/edit/", views.plan_edit, "edit"),
    ("<int:pk>/recalc/", views.plan_recalc, "recalc"),
    ("<int:pk>/draft/", views.plan_save_draft, "save_draft"),
    ("<int:pk>/status/", views.plan_status, "status"),
    ("<int:pk>/delete/", views.plan_delete, "delete"),
    ("<int:pk>/excel/", views.plan_export, "export"),
    ("<int:pk>/buy-list/", views.plan_order_list, "order_list"),
]

urlpatterns = [
    path("items/", views.item_lookup, name="item_lookup"),
    path("upload-form/", views.upload_template, name="upload_template"),
]
for base, name_prefix, kind in [("", "plan_", MrpPlan.Kind.PURCHASE), ("production/", "prod_", MrpPlan.Kind.PRODUCTION)]:
    urlpatterns += [path(base + route, view, {"kind": kind}, name=name_prefix + name) for route, view, name in ROUTES]
