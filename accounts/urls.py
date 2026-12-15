from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = "accounts"
urlpatterns = [
    path("login/", views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password/", views.password_change, name="password_change"),
    path("users/", views.user_list, name="user_list"),
    path("users/new/", views.user_create, name="user_create"),
    path("users/upload/", views.user_upload, name="user_upload"),
    path("users/upload-form/", views.user_upload_template, name="user_upload_template"),
    path("users/<int:pk>/", views.user_edit, name="user_edit"),
    path("users/<int:pk>/unlock/", views.user_unlock, name="user_unlock"),
    path("users/<int:pk>/active/", views.user_set_active, name="user_set_active"),
    path("users/<int:pk>/set-password/", views.user_set_password, name="user_set_password"),
    path("users/<int:pk>/reset-password/", views.user_reset_password, name="user_reset_password"),
    path("history/", views.login_history, name="login_history"),
]
