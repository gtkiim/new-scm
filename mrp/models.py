"""구매 MRP / 생산 MRP. 상위품목과 필요수량·필요일을 넣으면 SAP BOM을 전개해 업체별 초안을 만듭니다.

- 구매 MRP: 품목 마스터 계획 데이터 탭의 조달방법이 '구매'(B)인 하위품목 → 구매오더 초안
- 생산 MRP: 조달방법이 '생산'(M)인 하위품목 → 사내 생산오더 초안 (업체 없이 한 묶음)

SAP에는 아무것도 쓰지 않습니다. 구매담당이 초안을 보고 B1에서 직접 발주를 넣습니다.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone


class MrpPlan(models.Model):
    class Kind(models.TextChoices):
        PURCHASE = "purchase", "구매 MRP"
        PRODUCTION = "production", "생산 MRP"

    class Status(models.TextChoices):
        DRAFT = "draft", "작성 중"
        ORDERED = "ordered", "발주 완료"

    kind = models.CharField("종류", max_length=10, choices=Kind.choices, default=Kind.PURCHASE, db_index=True)
    number = models.CharField("MRP 번호", max_length=20, unique=True)
    title = models.CharField("제목", max_length=200)
    note = models.TextField("메모", blank=True)
    status = models.CharField("상태", max_length=10, choices=Status.choices, default=Status.DRAFT, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    calculated_at = models.DateTimeField("계산 시각", null=True, blank=True)
    calc_error = models.TextField("계산 오류", blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "구매 MRP"
        verbose_name_plural = "구매 MRP"

    def __str__(self):
        return f"{self.number} {self.title}"

    @property
    def is_locked(self):
        return self.status == self.Status.ORDERED

    @property
    def is_production(self):
        return self.kind == self.Kind.PRODUCTION

    @property
    def method_label(self):
        return "생산" if self.is_production else "구매"

    @property
    def url_prefix(self):
        return "mrp:prod_" if self.is_production else "mrp:plan_"

    @classmethod
    def next_number(cls, kind=Kind.PURCHASE):
        # 구매 MRP: M2612-001, 생산 MRP: P2612-001
        letter = "P" if kind == cls.Kind.PRODUCTION else "M"
        prefix = f"{letter}{timezone.localdate():%y%m}-"
        last = cls.objects.filter(number__startswith=prefix).order_by("-number").values_list("number", flat=True).first()
        seq = int(last.rsplit("-", 1)[1]) + 1 if last else 1
        return f"{prefix}{seq:03d}"


class MrpDemand(models.Model):
    """상위품목 한 줄: 무엇을 언제까지 몇 개 만들어야 하는지 + 계산 결과(재고 차감 후 부족분)."""

    plan = models.ForeignKey(MrpPlan, on_delete=models.CASCADE, related_name="demands")
    line_no = models.PositiveIntegerField()
    item_code = models.CharField("상위품목코드", max_length=50)
    item_name = models.CharField("품목명", max_length=200, blank=True)
    unit = models.CharField("단위", max_length=20, blank=True)
    quantity = models.DecimalField("필요수량", max_digits=19, decimal_places=4)
    need_date = models.DateField("필요일")
    # 계산 결과
    on_hand = models.DecimalField("상위품목 재고 차감", max_digits=19, decimal_places=4, default=0)
    net_qty = models.DecimalField("전개 수량", max_digits=19, decimal_places=4, default=0)
    has_bom = models.BooleanField("BOM 있음", default=True)

    class Meta:
        ordering = ["plan", "line_no"]


class MrpLine(models.Model):
    """하위품목(구매품) 한 줄: 소요량 합계, 재고·미입고 차감, MOQ 반영 → 구매오더 초안 수량."""

    plan = models.ForeignKey(MrpPlan, on_delete=models.CASCADE, related_name="lines")
    item_code = models.CharField("품목코드", max_length=50)
    item_name = models.CharField("품목명", max_length=200, blank=True)
    unit = models.CharField("단위", max_length=20, blank=True)
    gross_qty = models.DecimalField("소요량", max_digits=19, decimal_places=4, default=0)
    on_hand = models.DecimalField("재고", max_digits=19, decimal_places=4, default=0)
    on_order = models.DecimalField("미입고 발주", max_digits=19, decimal_places=4, default=0)
    shortage = models.DecimalField("부족분", max_digits=19, decimal_places=4, default=0)
    moq = models.DecimalField("MOQ", max_digits=19, decimal_places=4, default=0)
    multiple = models.DecimalField("주문 배수", max_digits=19, decimal_places=4, default=0)
    suggested_qty = models.DecimalField("계산 수량", max_digits=19, decimal_places=4, default=0)
    order_qty = models.DecimalField("발주 수량", max_digits=19, decimal_places=4, default=0)
    default_vendor_code = models.CharField("SAP 기본 공급업체", max_length=50, blank=True)
    vendor = models.ForeignKey(
        "sap.BusinessPartner", null=True, blank=True, on_delete=models.PROTECT, related_name="+", db_column="vendor_code"
    )
    lead_days = models.IntegerField("제작기간(일)", null=True, blank=True)
    need_date = models.DateField("필요일", null=True, blank=True)
    order_by = models.DateField("발주 마감일", null=True, blank=True)
    price = models.DecimalField("최근 구매단가", max_digits=19, decimal_places=4, default=0)
    sources = models.JSONField("어느 상위품목에서", default=list, blank=True)
    edited = models.BooleanField("직접 고침", default=False)
    in_scope = models.BooleanField("이 MRP 대상 (조달방법 일치)", default=True)

    class Meta:
        ordering = ["plan", "vendor_id", "order_by", "item_code"]
        constraints = [models.UniqueConstraint(fields=["plan", "item_code"], name="uniq_mrp_line_item")]

    @property
    def amount(self):
        return self.order_qty * self.price

    def is_late(self, today):
        return self.order_qty > 0 and self.order_by is not None and self.order_by < today
