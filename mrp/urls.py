from django.urls import path

from . import views

app_name = "mrp"
urlpatterns = [
    path("", views.plan_list, name="plan_list"),
    path("items/", views.item_lookup, name="item_lookup"),
    path("new/", views.plan_create, name="plan_create"),
    path("<int:pk>/", views.plan_detail, name="plan_detail"),
    path("<int:pk>/edit/", views.plan_edit, name="plan_edit"),
    path("<int:pk>/recalc/", views.plan_recalc, name="plan_recalc"),
    path("<int:pk>/draft/", views.plan_save_draft, name="plan_save_draft"),
    path("<int:pk>/status/", views.plan_status, name="plan_status"),
    path("<int:pk>/delete/", views.plan_delete, name="plan_delete"),
    path("<int:pk>/excel/", views.plan_export, name="plan_export"),
]
