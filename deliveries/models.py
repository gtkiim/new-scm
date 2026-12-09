"""납품서. 외주업체가 미결 발주 줄을 골라 이번에 보낼 수량을 적어 만듭니다.

상태 흐름: 납품 예정(submitted) → 입고 완료(received) 또는 취소(canceled).
입고 완료나 취소가 된 납품서는 더 이상 고칠 수 없습니다.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone


class Delivery(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "submitted", "납품 예정"
        RECEIVED = "received", "입고 완료"
        CANCELED = "canceled", "취소"

    number = models.CharField("납품서 번호", max_length=20, unique=True)
    partner = models.ForeignKey(
        "sap.BusinessPartner", on_delete=models.PROTECT, related_name="deliveries", db_column="card_code"
    )
    ship_date = models.DateField("출하일")
    arrival_date = models.DateField("입고 예정일")
    vehicle = models.CharField("차량·운송", max_length=100, blank=True)
    note = models.CharField("비고", max_length=300, blank=True)
    status = models.CharField("상태", max_length=10, choices=Status.choices, default=Status.SUBMITTED, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    received_at = models.DateTimeField(null=True, blank=True)
    receive_note = models.CharField("입고 메모", max_length=300, blank=True)
    received_via_sap = models.BooleanField("SAP 입고로 자동 완료", default=False)
    canceled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    canceled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField("취소 사유", max_length=300, blank=True)
    print_count = models.PositiveIntegerField("출력 횟수", default=0)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "납품서"
        verbose_name_plural = "납품서"

    def __str__(self):
        return self.number

    @property
    def is_locked(self):
        return self.status != self.Status.SUBMITTED

    @classmethod
    def next_number(cls):
        prefix = f"D{timezone.localdate():%y%m}-"
        last = cls.objects.filter(number__startswith=prefix).order_by("-number").values_list("number", flat=True).first()
        seq = int(last.rsplit("-", 1)[1]) + 1 if last else 1
        return f"{prefix}{seq:04d}"


class DeliveryLine(models.Model):
    delivery = models.ForeignKey(Delivery, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveIntegerField()
    # 발주 줄이 SAP에서 지워져도 납품서 기록은 남도록 값도 함께 저장
    po_line = models.ForeignKey(
        "sap.PurchaseOrderLine", null=True, blank=True, on_delete=models.SET_NULL, related_name="delivery_lines"
    )
    po_doc_entry = models.IntegerField("SAP 문서번호")
    po_doc_num = models.IntegerField("발주번호")
    po_line_num = models.IntegerField("발주 줄")
    item_code = models.CharField("품목코드", max_length=50)
    description = models.CharField("품목명", max_length=200, blank=True)
    unit = models.CharField("단위", max_length=20, blank=True)
    quantity = models.DecimalField("납품 수량", max_digits=19, decimal_places=4)
    lot_no = models.CharField("LOT", max_length=50, blank=True)
    package_qty = models.PositiveIntegerField("포장수량", null=True, blank=True)
    price = models.DecimalField("발주단가", max_digits=19, decimal_places=4, null=True, blank=True)
    received_qty = models.DecimalField("SAP 입고 수량", max_digits=19, decimal_places=4, default=0)

    class Meta:
        ordering = ["line_no"]
        indexes = [models.Index(fields=["po_doc_entry", "po_line_num"])]

    @property
    def amount(self):
        return (self.price or 0) * self.quantity

    @property
    def fully_received(self):
        return self.received_qty >= self.quantity


class ReceiptMatch(models.Model):
    """SAP 입고 줄의 수량 중 어느 만큼이 어느 납품서 줄에 해당하는지."""

    delivery_line = models.ForeignKey(DeliveryLine, on_delete=models.CASCADE, related_name="matches")
    receipt_line = models.ForeignKey("sap.GoodsReceiptLine", on_delete=models.CASCADE, related_name="matches")
    quantity = models.DecimalField(max_digits=19, decimal_places=4)
    matched_at = models.DateTimeField(auto_now_add=True)
