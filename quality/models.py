"""시정조치(NCR)와 불량품 처리(반품·대체품·대금 차감·특채·폐기).

흐름
1. 구매담당이 NCR 발행: 불량 내용·수량·사진, 처리 방식을 고름 → 외주업체에 메일·알림톡
2. 외주업체가 원인·대책·적용일(대체품이면 납품 가능일)을 회신. 구매담당은 보완 요청으로 되돌릴 수 있음
3. 반품 처리는 구매담당이 모두 기록함: 반품 보냄(수량·날짜) → ERP 구매 반품 연결 → 대체품 입고 또는 대금 차감
4. 구매담당이 종결. 종결·취소된 NCR은 더 고칠 수 없음

SAP에는 아무것도 쓰지 않습니다. ERP 반품 문서는 구매담당이 B1에서 만들고, 여기서는 번호만 연결합니다.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from orders.files import ncr_upload_to


class Ncr(models.Model):
    class Status(models.TextChoices):
        ISSUED = "issued", "회신 대기"
        REPLIED = "replied", "회신 받음"
        CLOSED = "closed", "종결"
        CANCELED = "canceled", "취소"

    class Disposition(models.TextChoices):
        REPLACE = "replace", "반품 · 대체품 요청"
        CREDIT = "credit", "반품 · 대금 차감"
        USE_AS_IS = "use_as_is", "특채(그대로 사용)"
        SCRAP = "scrap", "폐기(업체 부담)"

    class DefectType(models.TextChoices):
        DIMENSION = "dimension", "치수"
        APPEARANCE = "appearance", "외관"
        FUNCTION = "function", "기능·성능"
        MATERIAL = "material", "재질"
        QUANTITY = "quantity", "수량·포장"
        OTHER = "other", "기타"

    RETURNS = (Disposition.REPLACE, Disposition.CREDIT)

    number = models.CharField("NCR 번호", max_length=20, unique=True)
    partner = models.ForeignKey("sap.BusinessPartner", on_delete=models.PROTECT, related_name="ncrs")
    po_doc_entry = models.IntegerField("발주 SAP 문서번호", null=True, blank=True)
    po_doc_num = models.IntegerField("발주번호", null=True, blank=True)
    delivery = models.ForeignKey("deliveries.Delivery", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="ncrs")
    item_code = models.CharField("품목코드", max_length=50, blank=True)
    item_name = models.CharField("품목명", max_length=200)
    unit = models.CharField("단위", max_length=20, blank=True)
    lot_no = models.CharField("LOT", max_length=50, blank=True)
    defect_qty = models.DecimalField("불량 수량", max_digits=19, decimal_places=4)
    defect_type = models.CharField("불량 유형", max_length=12, choices=DefectType.choices, default=DefectType.DIMENSION)
    description = models.TextField("불량 내용")
    found_date = models.DateField("발견일", default=timezone.localdate)
    reply_due = models.DateField("회신 기한")
    disposition = models.CharField("처리 방식", max_length=12, choices=Disposition.choices, default=Disposition.REPLACE)
    status = models.CharField("상태", max_length=10, choices=Status.choices, default=Status.ISSUED, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    first_viewed_at = models.DateTimeField("업체가 처음 본 시각", null=True, blank=True)
    reminder_count = models.PositiveIntegerField("독촉 횟수", default=0)
    last_reminded_at = models.DateTimeField("마지막 독촉", null=True, blank=True)

    # 외주업체 회신
    cause = models.TextField("발생 원인", blank=True)
    countermeasure = models.TextField("재발 방지 대책", blank=True)
    apply_date = models.DateField("대책 적용일", null=True, blank=True)
    replace_promise = models.DateField("대체품 납품 가능일", null=True, blank=True)
    replied_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="+")
    replied_at = models.DateTimeField(null=True, blank=True)
    rework_note = models.CharField("보완 요청 내용", max_length=300, blank=True)
    rework_count = models.PositiveIntegerField("보완 요청 횟수", default=0)

    # 반품 처리 (구매담당)
    return_qty = models.DecimalField("반품 수량", max_digits=19, decimal_places=4, null=True, blank=True)
    returned_at = models.DateField("반품 보낸 날", null=True, blank=True)
    sap_return_entry = models.IntegerField("ERP 반품 SAP 문서번호", null=True, blank=True)
    sap_return_num = models.IntegerField("ERP 반품번호", null=True, blank=True)
    replace_due = models.DateField("대체품 납기", null=True, blank=True)
    replaced_qty = models.DecimalField("대체품 입고 수량", max_digits=19, decimal_places=4, default=0)
    replaced_at = models.DateField("대체품 입고일", null=True, blank=True)
    credit_amount = models.DecimalField("차감 금액(원)", max_digits=19, decimal_places=0, null=True, blank=True)
    process_note = models.CharField("처리 메모", max_length=300, blank=True)
    processed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+")
    processed_at = models.DateTimeField(null=True, blank=True)

    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)
    close_note = models.CharField("종결 메모", max_length=300, blank=True)
    canceled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+")
    canceled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField("취소 사유", max_length=300, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "시정조치(NCR)"
        verbose_name_plural = "시정조치(NCR)"

    def __str__(self):
        return f"{self.number} {self.item_name}"

    @classmethod
    def next_number(cls):
        prefix = f"N{timezone.localdate():%y%m}-"
        last = cls.objects.filter(number__startswith=prefix).order_by("-number").values_list("number", flat=True).first()
        seq = int(last.rsplit("-", 1)[1]) + 1 if last else 1
        return f"{prefix}{seq:03d}"

    @property
    def is_locked(self):
        return self.status in (self.Status.CLOSED, self.Status.CANCELED)

    @property
    def is_return(self):
        return self.disposition in self.RETURNS

    @property
    def return_qty_value(self):
        return self.return_qty if self.return_qty is not None else self.defect_qty

    def steps(self):
        """반품 처리 단계 [(이름, 끝났는지, 설명)]. 반품이 아닌 처리 방식은 빈 목록."""
        if not self.is_return:
            return []
        out = [
            ("반품 보냄", bool(self.returned_at),
             f"{self.returned_at:%m-%d} · {self.return_qty_value.normalize():f}{self.unit}" if self.returned_at else ""),
            ("ERP 반품 연결", bool(self.sap_return_num), f"반품 {self.sap_return_num}" if self.sap_return_num else ""),
        ]
        if self.disposition == self.Disposition.REPLACE:
            done = self.replaced_qty >= self.return_qty_value and self.replaced_qty > 0
            if self.replaced_qty:
                note = f"{self.replaced_qty.normalize():f}/{self.return_qty_value.normalize():f}{self.unit}"
                if self.replaced_at:
                    note += f" · {self.replaced_at:%m-%d}"
            elif self.replace_due:
                note = f"납기 {self.replace_due:%m-%d}"
            else:
                note = ""
            out.append(("대체품 입고", done, note))
        else:
            out.append(("대금 차감", self.credit_amount is not None,
                        f"{self.credit_amount:,}원" if self.credit_amount is not None else ""))
        return out

    @property
    def return_done(self):
        return all(done for _, done, _ in self.steps())

    @property
    def return_stage(self):
        """목록에 보일 반품 진행 한 줄. 반품이 아니면 빈 문자열."""
        steps = self.steps()
        if not steps:
            return ""
        nxt = next((name for name, done, _ in steps if not done), None)
        return "반품 처리 끝" if nxt is None else f"{nxt} 전"

    @property
    def replace_overdue(self):
        return (self.disposition == self.Disposition.REPLACE and not self.is_locked and self.replace_due
                and self.replace_due < timezone.localdate() and self.replaced_qty < self.return_qty_value)


class NcrFile(models.Model):
    class Kind(models.TextChoices):
        DEFECT = "defect", "불량 사진·자료"
        REPLY = "reply", "업체 회신 자료"

    ncr = models.ForeignKey(Ncr, on_delete=models.CASCADE, related_name="files")
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.DEFECT)
    file = models.FileField(upload_to=ncr_upload_to)
    original_name = models.CharField(max_length=255)
    size = models.PositiveBigIntegerField(default=0)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    uploaded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["uploaded_at"]

    @property
    def is_image(self):
        return self.original_name.lower().rsplit(".", 1)[-1] in ("png", "jpg", "jpeg")
