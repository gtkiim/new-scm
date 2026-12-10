from django.urls import path

from . import views
from .models import MrpPlan

app_name = "mrp"

# 구매 MRP는 /mrp/ (이름 plan_*), 생산 MRP는 /mrp/production/ (이름 prod_*), 자동 발주 제안은 /mrp/auto/ (auto_*). 같은 화면을 kind로 나눠 씀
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

urlpatterns = [path("items/", views.item_lookup, name="item_lookup")]
for base, name_prefix, kind in [("", "plan_", MrpPlan.Kind.PURCHASE), ("production/", "prod_", MrpPlan.Kind.PRODUCTION),
                                ("auto/", "auto_", MrpPlan.Kind.AUTO)]:
    urlpatterns += [path(base + route, view, {"kind": kind}, name=name_prefix + name) for route, view, name in ROUTES]
