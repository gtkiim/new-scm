from .models import ActivityLog


def client_ip(request):
    if request is None:
        return None
    from axes.helpers import get_client_ip_address

    try:
        return get_client_ip_address(request) or None
    except Exception:  # pragma: no cover
        return request.META.get("REMOTE_ADDR")


def log_activity(request, action, target="", user=None, **detail):
    return ActivityLog.objects.create(
        user=user if user is not None else (request.user if request and request.user.is_authenticated else None),
        action=action,
        target=str(target)[:200],
        detail=detail,
        ip=client_ip(request),
    )
