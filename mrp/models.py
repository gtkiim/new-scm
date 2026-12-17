"""구매 MRP / 생산 MRP. 상위품목과 필요수량·필요일을 넣으면 SAP BOM을 전개해 업체별 초안을 만듭니다.

- 구매 MRP: 품목 마스터 계획 데이터 탭의 조달방법이 '구매'(B)인 하위품목 → 구매오더 초안
- 생산 MRP: 조달방법이 '생산'(M)인 하위품목 → 사내 생산오더 초안 (업체 없이 한 묶음)
- 생산오더번호 MRP: 상위품목 대신 ERP 생산오더번호를 넣으면 그 오더의 자재 목록(WOR1)에서 아직 출고 안 된 양으로 계산.
  나머지는 생산 MRP와 같음

SAP에는 아무것도 쓰지 않습니다. 구매담당이 초안을 보고 B1에서 직접 발주를 넣습니다.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone


class MrpPlan(models.Model):
    class Kind(models.TextChoices):
        PURCHASE = "purchase", "구매 MRP"
        PRODUCTION = "production", "생산품목번호 MRP"
        AUTO = "auto", "자동 발주 제안"
        ORDER = "order", "생산오더번호 MRP"

    class Status(models.TextChoices):
        DRAFT = "draft", "작성 중"
        REQUESTED = "requested", "승인 대기"
        APPROVED = "approved", "승인"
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
    # 자동 발주 제안 계산 조건 (사용량 본 일수, 확보 일수, 안전 일수)
    params = models.JSONField("계산 조건", default=dict, blank=True)
    # 승인
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    requested_at = models.DateTimeField("승인 요청 시각", null=True, blank=True)
    request_note = models.CharField("요청 메모", max_length=300, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField("승인·반려 시각", null=True, blank=True)
    decision_note = models.CharField("승인·반려 메모", max_length=300, blank=True)
    returned = models.BooleanField("반려됨", default=False)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "구매 MRP"
        verbose_name_plural = "구매 MRP"

    def __str__(self):
        return f"{self.number} {self.title}"

    @property
    def is_locked(self):
        """작성 중이 아니면(승인 대기, 승인, 발주 완료) 수량·업체를 고칠 수 없음."""
        return self.status != self.Status.DRAFT

    @property
    def lock_message(self):
        return {
            self.Status.REQUESTED: "승인 대기 중에는 고칠 수 없습니다. 먼저 승인 요청을 거둬 주세요.",
            self.Status.APPROVED: "승인된 초안은 고칠 수 없습니다. 고치려면 '작성 중으로 되돌리기' 후 다시 승인을 받아 주세요.",
        }.get(self.status, "발주 완료로 바꾼 MRP는 고칠 수 없습니다. 먼저 '작성 중'으로 되돌려 주세요.")

    @property
    def is_production(self):
        """사내 생산 초안 (생산 MRP, 생산오더번호 MRP): 업체 없음, 조달방법 '생산'인 품목만."""
        return self.kind in (self.Kind.PRODUCTION, self.Kind.ORDER)

    @property
    def is_order(self):
        return self.kind == self.Kind.ORDER

    @property
    def is_auto(self):
        return self.kind == self.Kind.AUTO

    @property
    def method_label(self):
        return "생산" if self.is_production else "구매"

    @property
    def url_prefix(self):
        return URL_PREFIX[self.kind]

    def get_absolute_url(self):
        from django.urls import reverse

        return reverse(f"{self.url_prefix}detail", args=[self.pk])

    @classmethod
    def next_number(cls, kind=Kind.PURCHASE):
        # 구매 MRP: M2612-001, 생산 MRP: P2612-001, 생산오더번호 MRP: W2612-001, 자동 발주 제안: A2612-001
        letter = {cls.Kind.PRODUCTION: "P", cls.Kind.ORDER: "W", cls.Kind.AUTO: "A"}.get(kind, "M")
        prefix = f"{letter}{timezone.localdate():%y%m}-"
        last = cls.objects.filter(number__startswith=prefix).order_by("-number").values_list("number", flat=True).first()
        seq = int(last.rsplit("-", 1)[1]) + 1 if last else 1
        return f"{prefix}{seq:03d}"


URL_PREFIX = {MrpPlan.Kind.PURCHASE: "mrp:plan_", MrpPlan.Kind.PRODUCTION: "mrp:prod_", MrpPlan.Kind.ORDER: "mrp:word_",
              MrpPlan.Kind.AUTO: "mrp:auto_"}


class MrpDemand(models.Model):
    """상위품목 한 줄: 무엇을 언제까지 몇 개 만들어야 하는지 + 계산 결과(재고 차감 후 부족분)."""

    plan = models.ForeignKey(MrpPlan, on_delete=models.CASCADE, related_name="demands")
    line_no = models.PositiveIntegerField()
    order_num = models.IntegerField("생산오더번호", null=True, blank=True)  # 생산오더번호 MRP만 (OWOR.DocNum)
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
    # 자동 발주 제안
    daily_usage = models.DecimalField("하루 사용량", max_digits=19, decimal_places=4, default=0)
    safety_stock = models.DecimalField("안전재고", max_digits=19, decimal_places=4, default=0)

    class Meta:
        ordering = ["plan", "vendor_id", "order_by", "item_code"]
        constraints = [models.UniqueConstraint(fields=["plan", "item_code"], name="uniq_mrp_line_item")]

    @property
    def amount(self):
        return self.order_qty * self.price

    def is_late(self, today):
        return self.order_qty > 0 and self.order_by is not None and self.order_by < today


class AssemblyPriority(models.Model):
    """조립가능 화면의 납기 우선순위: 1 긴급, 2 우선 (없는 오더는 보통). 긴급 → 우선 → 보통 순, 같은 단계는 납기순으로 재고를 받음. SCM에만 저장, SAP에는 쓰지 않음."""

    doc_num = models.IntegerField("생산오더번호", primary_key=True)
    priority = models.PositiveIntegerField("납기 우선순위")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "조립가능 납기 우선순위"
        verbose_name_plural = "조립가능 납기 우선순위"


class AssemblyExclusion(models.Model):
    """조립가능에서 한 생산오더의 자재 하나를 계산에서 뺀 것 (필요 없는 자재). BOM·ERP 오더는 그대로 두고 SCM에만 저장.
    그 오더에서만 빠지고, 빠진 자재는 재고를 쓰지 않음. 되돌리면 행을 지움."""

    doc_num = models.IntegerField("생산오더번호", db_index=True)
    item_code = models.CharField("자재 품목코드", max_length=50)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "조립가능 제외 자재"
        verbose_name_plural = "조립가능 제외 자재"
        constraints = [models.UniqueConstraint(fields=["doc_num", "item_code"], name="uniq_asm_exclusion")]
