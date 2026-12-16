"""새 SCM 자체 표: 발주 확인 기록. SAP와 기존 SCM에는 반영하지 않습니다."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class PoConfirmation(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "확정"
        NEEDS_RECONFIRM = "needs_reconfirm", "변경됨, 재수락 필요"
        CANCELED = "canceled", "확정 취소"
        REJECTED = "rejected", "거부"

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
    reject_reason = models.TextField("거부 사유", blank=True)

    class Meta:
        ordering = ["-confirmed_at"]
        constraints = [
            models.UniqueConstraint(fields=["po"], condition=Q(is_current=True), name="one_current_confirmation")
        ]
        verbose_name = "발주 확인"
        verbose_name_plural = "발주 확인"


def drawing_path(instance, filename):
    import uuid
    from pathlib import Path

    ext = Path(filename).suffix.lower()
    # 실제 파일 이름은 추측할 수 없게 무작위로. 원래 이름은 original_name에 보관
    return f"drawings/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{ext}"


class Drawing(models.Model):
    """품목 도면. 구매관리자가 올리고, 그 품목이 든 발주를 받은 외주업체가 내려받음.

    같은 품목의 모든 발주에서 가장 최근에 올린 도면이 '현재 도면'입니다.
    """

    item_code = models.CharField("품목코드", max_length=50, db_index=True)
    revision = models.CharField("개정", max_length=20)
    file = models.FileField(upload_to=drawing_path)
    original_name = models.CharField("파일 이름", max_length=255)
    size = models.PositiveBigIntegerField(default=0)
    note = models.CharField("메모", max_length=300, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    uploaded_at = models.DateTimeField(default=timezone.now)
    source_po = models.IntegerField("올린 발주(SAP 문서번호)", null=True, blank=True)
    is_active = models.BooleanField("사용", default=True)
    deactivated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    deactivated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["item_code", "-uploaded_at"]
        verbose_name = "도면"
        verbose_name_plural = "도면"

    def __str__(self):
        return f"{self.item_code} Rev.{self.revision}"


class PoUrgency(models.Model):
    """구매담당이 발주에 붙이는 긴급도. 없으면 보통. SCM에만 저장, SAP에는 쓰지 않음."""

    class Level(models.IntegerChoices):
        URGENT = 1, "긴급"
        HIGH = 2, "우선"

    po = models.OneToOneField(
        "sap.PurchaseOrder", on_delete=models.DO_NOTHING, db_constraint=False, related_name="urgency", primary_key=True
    )
    level = models.PositiveSmallIntegerField("긴급도", choices=Level.choices)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "발주 긴급도"
        verbose_name_plural = "발주 긴급도"
