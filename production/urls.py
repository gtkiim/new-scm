from django.urls import path

from . import views

app_name = "production"
urlpatterns = [
    path("results/", views.results, name="results"),
    path("sequence/", views.sequence, name="sequence"),
]
