from django.urls import path

from . import views

app_name = "deliveries"
urlpatterns = [
    path("", views.delivery_list, name="list"),
    path("new/", views.delivery_create, name="create"),
    path("print/", views.delivery_print_many, name="print_many"),
    path("returns/", views.return_list, name="returns"),
    path("returns/<int:doc_entry>/", views.return_detail, name="return_detail"),
    path("bulk/", views.delivery_bulk, name="bulk"),
    path("<int:pk>/", views.delivery_detail, name="detail"),
    path("<int:pk>/print/", views.delivery_print, name="print"),
    path("<int:pk>/receive/", views.delivery_receive, name="receive"),
    path("<int:pk>/cancel/", views.delivery_cancel, name="cancel"),
]
