from django.contrib import admin
from django.urls import include, path

from dashboard.help import help_index, help_page
from dashboard.views import healthz

admin.site.site_header = "새 SCM 관리 (비상용)"

urlpatterns = [
    path("", include("dashboard.urls")),
    path("accounts/", include("accounts.urls")),
    path("orders/", include("orders.urls")),
    path("quotes/", include("quotes.urls")),
    path("deliveries/", include("deliveries.urls")),
    path("mrp/", include("mrp.urls")),
    path("analysis/", include("analysis.urls")),
    path("contracts/", include("contracts.urls")),
    path("evaluation/", include("evaluation.urls")),
    path("quality/", include("quality.urls")),
    path("production/", include("production.urls")),
    path("django-admin/", admin.site.urls),
    path("m/", include("mobile.urls")),
    path("help/", help_index, name="help"),
    path("help/<slug:guide>/", help_page, name="help_page"),
    path("healthz", healthz),
]
