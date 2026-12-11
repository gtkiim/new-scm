from django.urls import path

from . import views

app_name = "evaluation"
urlpatterns = [
    path("", views.vendor_list, name="list"),
    path("export.xlsx", views.vendor_export, name="export"),
    path("<str:code>/", views.vendor_detail, name="detail"),
]
