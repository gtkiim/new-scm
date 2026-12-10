from django.urls import path

from . import views

app_name = "contracts"
urlpatterns = [
    path("", views.contract_list, name="list"),
    path("new/", views.contract_create, name="create"),
    path("check/", views.contract_check, name="check"),
    path("<int:pk>/", views.contract_edit, name="edit"),
    path("<int:pk>/end/", views.contract_end, name="end"),
]
