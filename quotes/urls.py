from django.urls import path

from . import views

app_name = "quotes"
urlpatterns = [
    path("", views.rfq_list, name="rfq_list"),
    path("new/", views.rfq_create, name="rfq_create"),
    path("<int:pk>/", views.rfq_detail, name="rfq_detail"),
    path("<int:pk>/edit/", views.rfq_edit, name="rfq_edit"),
    path("<int:pk>/files/", views.rfq_add_files, name="rfq_add_files"),
    path("<int:pk>/remind/", views.rfq_remind, name="rfq_remind"),
    path("<int:pk>/complete/", views.rfq_complete, name="rfq_complete"),
    path("<int:pk>/reply/<int:vendor_pk>/", views.rfq_reply, name="rfq_reply"),
    path("<int:pk>/select/<int:vendor_pk>/", views.rfq_select, name="rfq_select"),
    path("files/<int:pk>/", views.rfq_file_download, name="rfq_file_download"),
    path("files/<int:pk>/delete/", views.rfq_file_delete, name="rfq_file_delete"),
    path("reply-files/<int:pk>/", views.reply_file_download, name="reply_file_download"),
]
