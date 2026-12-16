from django.urls import path

from . import views

app_name = "m"
urlpatterns = [
    path("", views.home, name="home"),
    path("pc/", views.use_pc, name="pc"),
    path("po/", views.po_list, name="po_list"),
    path("po/<int:doc_entry>/", views.po_detail, name="po_detail"),
    path("po/<int:doc_entry>/accept/", views.po_accept, name="po_accept"),
    path("po/<int:doc_entry>/reject/", views.po_reject, name="po_reject"),
    path("dn/", views.dn_list, name="dn_list"),
    path("dn/<str:number>/", views.dn_detail, name="dn_detail"),
    path("dn/<str:number>/receive/", views.dn_receive, name="dn_receive"),
    path("ncr/", views.ncr_list, name="ncr_list"),
    path("ncr/<int:pk>/", views.ncr_detail, name="ncr_detail"),
]
