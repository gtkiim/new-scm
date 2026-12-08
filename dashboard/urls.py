from django.urls import path

from . import views

app_name = "dashboard"
urlpatterns = [
    path("", views.home, name="home"),
    path("sync/", views.sync_status, name="sync_status"),
    path("sync/run/", views.sync_now, name="sync_now"),
    path("delivery/new/", views.coming_soon, {"key": "delivery_create"}, name="delivery_create"),
    path("delivery/", views.coming_soon, {"key": "delivery_list"}, name="delivery_list"),
    path("quality/ncr/", views.coming_soon, {"key": "ncr_list"}, name="ncr_list"),
]
