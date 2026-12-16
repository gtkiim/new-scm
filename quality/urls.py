from django.urls import path

from . import views

app_name = "quality"
urlpatterns = [
    path("", views.ncr_list, name="ncr_list"),
    path("new/", views.ncr_create, name="ncr_create"),
    path("<int:pk>/", views.ncr_detail, name="ncr_detail"),
    path("<int:pk>/edit/", views.ncr_edit, name="ncr_edit"),
    path("<int:pk>/reply/", views.ncr_reply, name="ncr_reply"),
    path("<int:pk>/process/", views.ncr_process, name="ncr_process"),
    path("<int:pk>/remind/", views.ncr_remind, name="ncr_remind"),
    path("<int:pk>/rework/", views.ncr_rework, name="ncr_rework"),
    path("<int:pk>/close/", views.ncr_close, name="ncr_close"),
    path("<int:pk>/cancel/", views.ncr_cancel, name="ncr_cancel"),
    path("<int:pk>/files/", views.ncr_add_files, name="ncr_add_files"),
    path("files/<int:pk>/", views.ncr_file, name="ncr_file"),
    path("files/<int:pk>/view/", views.ncr_file, {"inline": True}, name="ncr_file_view"),
]
