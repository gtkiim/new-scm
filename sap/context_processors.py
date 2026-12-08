from django.conf import settings


def sync_status(request):
    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return {}
    from .sync import consecutive_failures, last_success

    last = last_success()
    return {
        "SAP_SYNCED_AT": last.started_at if last else None,
        "SAP_SYNC_FAILING": consecutive_failures() >= settings.SAP_SYNC_ALERT_FAILURES,
    }
