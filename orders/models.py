"""새 SCM 자체 표: 발주 확인 기록. SAP와 기존 SCM에는 반영하지 않습니다."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class PoConfirmation(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "확인"
        NEEDS_RECONFIRM = "needs_reconfirm", "변경됨, 재확인 필요"
        CANCELED = "canceled", "확인 취소"

    # 복사본 표가 다시 만들어져도 확인 기록이 지워지지 않도록 SAP 문서번호를 그대로 보관 (FK 제약 없음)
    po = models.ForeignKey(
        "sap.PurchaseOrder", on_delete=models.DO_NOTHING, db_constraint=False, related_name="confirmations"
    )
    status = models.CharField("상태", max_length=20, choices=Status.choices, default=Status.CONFIRMED)
    is_current = models.BooleanField(default=True)
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    confirmed_at = models.DateTimeField("확인 시각", default=timezone.now)
    confirmed_ip = models.GenericIPAddressField(null=True, blank=True)
    snapshot = models.JSONField("확인 당시 발주 내용", default=dict)
    changed_at = models.DateTimeField("변경 감지 시각", null=True, blank=True)
    canceled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    canceled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.TextField("취소 사유", blank=True)

    class Meta:
        ordering = ["-confirmed_at"]
        constraints = [
            models.UniqueConstraint(fields=["po"], condition=Q(is_current=True), name="one_current_confirmation")
        ]
        verbose_name = "발주 확인"
        verbose_name_plural = "발주 확인"
