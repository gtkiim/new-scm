from django.urls import path

from . import views

app_name = "production"
urlpatterns = [
    path("results/", views.results, name="results"),
    path("results/excel/", views.results_export, name="results_export"),
    path("sequence/", views.sequence, name="sequence"),
    path("order-check/", views.order_check, name="order_check"),
    path("sequence/excel/", views.sequence_export, name="sequence_export"),
]
