from axes.signals import user_locked_out
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.db.models.signals import pre_save
from django.dispatch import receiver
from django.utils import timezone

from .models import LoginEvent, PasswordHistory, User
from .utils import client_ip


def _ua(request):
    return (request.META.get("HTTP_USER_AGENT", "") if request else "")[:300]


@receiver(user_logged_in)
def on_login(sender, request, user, **kwargs):
    LoginEvent.objects.create(
        user=user, username=user.username, kind=LoginEvent.Kind.SUCCESS, ip=client_ip(request), user_agent=_ua(request)
    )


@receiver(user_login_failed)
def on_login_failed(sender, credentials, request=None, **kwargs):
    username = (credentials or {}).get("username", "")[:150]
    LoginEvent.objects.create(
        user=User.objects.filter(username=username).first(),
        username=username,
        kind=LoginEvent.Kind.FAILED,
        ip=client_ip(request),
        user_agent=_ua(request),
    )


@receiver(user_locked_out)
def on_locked(sender, request, username, ip_address, **kwargs):
    username = (username or "")[:150]
    LoginEvent.objects.create(
        user=User.objects.filter(username=username).first(),
        username=username,
        kind=LoginEvent.Kind.LOCKED,
        ip=ip_address or client_ip(request),
        user_agent=_ua(request),
    )


@receiver(user_logged_out)
def on_logout(sender, request, user, **kwargs):
    if user is None:
        return
    LoginEvent.objects.create(
        user=user, username=user.username, kind=LoginEvent.Kind.LOGOUT, ip=client_ip(request), user_agent=_ua(request)
    )


@receiver(pre_save, sender=User)
def track_password_change(sender, instance, **kwargs):
    """비밀번호가 바뀌면 이전 해시를 이력에 남기고 변경 시각을 기록."""
    if not instance.pk:
        instance.password_changed_at = instance.password_changed_at or timezone.now()
        return
    old = User.objects.filter(pk=instance.pk).values_list("password", flat=True).first()
    if old and old != instance.password:
        PasswordHistory.objects.create(user_id=instance.pk, password=old)
        instance.password_changed_at = timezone.now()
