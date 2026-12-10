from django.urls import path

from . import views

app_name = "analysis"
urlpatterns = [
    path("spend/", views.spend, name="spend"),
    path("spend/export.xlsx", views.spend_export, name="spend_export"),
    path("prices/", views.prices, name="prices"),
    path("prices/export.xlsx", views.prices_export, name="prices_export"),
]
