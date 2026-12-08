from django.urls import path

from . import views

app_name = "orders"
urlpatterns = [
    path("po/", views.po_list, name="po_list"),
    path("po/export.xlsx", views.po_export, name="po_export"),
    path("po/<int:doc_entry>/", views.po_detail, name="po_detail"),
    path("po/<int:doc_entry>/confirm/", views.po_confirm, name="po_confirm"),
    path("po/<int:doc_entry>/cancel/", views.po_cancel, name="po_cancel"),
    path("po/<int:doc_entry>/drawings/", views.drawing_upload, name="drawing_upload"),
    path("drawings/<int:pk>/", views.drawing_download, name="drawing_download"),
    path("drawings/<int:pk>/deactivate/", views.drawing_deactivate, name="drawing_deactivate"),
    path("work-orders/", views.wo_list, name="wo_list"),
]
