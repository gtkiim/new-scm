"""견적문의(RFQ). 발주와 상관없이 구매관리자가 외주업체에 견적을 요청하고 회신을 받습니다.

완료 처리하면 견적문의와 회신 모두 더 이상 고칠 수 없습니다.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from orders.files import rfq_reply_upload_to, rfq_upload_to


class Rfq(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "진행 중"
        COMPLETED = "completed", "완료"

    number = models.CharField("견적문의 번호", max_length=20, unique=True)
    title = models.CharField("제목", max_length=200)
    description = models.TextField("요청 내용", blank=True)
    reply_due = models.DateField("회신 기한")
    status = models.CharField("상태", max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_note = models.CharField("완료 메모", max_length=300, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "견적문의"
        verbose_name_plural = "견적문의"

    def __str__(self):
        return f"{self.number} {self.title}"

    @property
    def is_locked(self):
        return self.status == self.Status.COMPLETED

    @classmethod
    def next_number(cls):
        prefix = f"Q{timezone.localdate():%y%m}-"
        last = cls.objects.filter(number__startswith=prefix).order_by("-number").values_list("number", flat=True).first()
        seq = int(last.rsplit("-", 1)[1]) + 1 if last else 1
        return f"{prefix}{seq:03d}"


class RfqLine(models.Model):
    rfq = models.ForeignKey(Rfq, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveIntegerField()
    item_code = models.CharField("품목코드", max_length=50, blank=True)
    item_name = models.CharField("품목명", max_length=200)
    spec = models.CharField("규격", max_length=200, blank=True)
    quantity = models.DecimalField("수량", max_digits=19, decimal_places=4)
    unit = models.CharField("단위", max_length=20, blank=True)

    class Meta:
        ordering = ["rfq", "line_no"]


class RfqFile(models.Model):
    """견적문의 도면 (여러 장)."""

    rfq = models.ForeignKey(Rfq, on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to=rfq_upload_to)
    original_name = models.CharField(max_length=255)
    size = models.PositiveBigIntegerField(default=0)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    uploaded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["uploaded_at"]


class RfqVendor(models.Model):
    """견적문의를 받은 외주업체 한 곳과 그 회신."""

    class Status(models.TextChoices):
        WAITING = "waiting", "회신 대기"
        REPLIED = "replied", "회신"
        DECLINED = "declined", "견적 불가"

    rfq = models.ForeignKey(Rfq, on_delete=models.CASCADE, related_name="vendors")
    partner = models.ForeignKey("sap.BusinessPartner", on_delete=models.PROTECT, related_name="rfqs")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.WAITING, db_index=True)
    first_viewed_at = models.DateTimeField("처음 본 시각", null=True, blank=True)
    reminder_count = models.PositiveIntegerField("독촉 횟수", default=0)
    last_reminded_at = models.DateTimeField("마지막 독촉", null=True, blank=True)
    # 회신
    amount = models.DecimalField("견적 금액(원, 부가세 별도)", max_digits=19, decimal_places=0, null=True, blank=True)
    lead_days = models.PositiveIntegerField("납기(발주 후 일수)", null=True, blank=True)
    valid_until = models.DateField("견적 유효기간", null=True, blank=True)
    reply_note = models.TextField("회신 내용", blank=True)
    replied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    replied_at = models.DateTimeField(null=True, blank=True)
    # 구매담당이 견적 비교 후 고른 업체
    selected = models.BooleanField("선정", default=False)
    selected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    selected_at = models.DateTimeField(null=True, blank=True)
    select_reason = models.CharField("선정 사유", max_length=300, blank=True)

    class Meta:
        ordering = ["rfq", "partner__card_name"]
        constraints = [models.UniqueConstraint(fields=["rfq", "partner"], name="uniq_rfq_vendor")]


class RfqReplyPrice(models.Model):
    """외주업체가 회신한 품목별 단가 (선택). 견적 비교와 단가 계약에 씀. 품목 줄은 번호(line_no)로 가리킴."""

    vendor = models.ForeignKey(RfqVendor, on_delete=models.CASCADE, related_name="line_prices")
    line_no = models.PositiveIntegerField()
    price = models.DecimalField("단가(원)", max_digits=19, decimal_places=4)

    class Meta:
        ordering = ["vendor", "line_no"]
        constraints = [models.UniqueConstraint(fields=["vendor", "line_no"], name="uniq_reply_price")]


class RfqReplyFile(models.Model):
    """외주업체가 회신과 함께 올린 견적서 등."""

    vendor = models.ForeignKey(RfqVendor, on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to=rfq_reply_upload_to)
    original_name = models.CharField(max_length=255)
    size = models.PositiveBigIntegerField(default=0)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    uploaded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["uploaded_at"]
