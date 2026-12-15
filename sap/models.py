"""SAP Business One 복사본 표. 동기화 작업만 쓰고, 사람이 고치지 않습니다."""

from decimal import Decimal

from django.db import models


class BusinessPartner(models.Model):
    card_code = models.CharField("거래처코드", max_length=50, primary_key=True)  # OCRD.CardCode
    card_name = models.CharField("회사명", max_length=200)  # OCRD.CardName
    group_code = models.IntegerField("SAP 그룹", null=True, blank=True)  # OCRD.GroupCode
    active = models.BooleanField("사용", default=True)  # OCRD.validFor / frozenFor
    phone = models.CharField(max_length=50, blank=True)
    sap_updated_at = models.DateTimeField(null=True, blank=True)
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["card_name"]
        verbose_name = "거래처"
        verbose_name_plural = "거래처"

    def __str__(self):
        return f"{self.card_name} ({self.card_code})"


class Item(models.Model):
    item_code = models.CharField("품목코드", max_length=50, primary_key=True)  # OITM.ItemCode
    item_name = models.CharField("품목명", max_length=200)  # OITM.ItemName
    spec = models.CharField("규격", max_length=200, blank=True)
    unit = models.CharField("단위", max_length=20, blank=True)  # OITM.BuyUnitMsr
    active = models.BooleanField(default=True)
    sap_updated_at = models.DateTimeField(null=True, blank=True)
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["item_code"]
        verbose_name = "품목"
        verbose_name_plural = "품목"

    def __str__(self):
        return f"{self.item_code} {self.item_name}"


class PurchaseOrder(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "미결"
        CLOSED = "closed", "마감"
        CANCELED = "canceled", "취소"

    doc_entry = models.IntegerField("SAP 문서번호", primary_key=True)  # OPOR.DocEntry
    doc_num = models.IntegerField("발주번호", db_index=True)  # OPOR.DocNum
    partner = models.ForeignKey(
        BusinessPartner, on_delete=models.PROTECT, related_name="purchase_orders", db_column="card_code"
    )
    doc_date = models.DateField("발주일", db_index=True)
    doc_due_date = models.DateField("납기일", db_index=True)
    status = models.CharField("상태", max_length=10, choices=Status.choices, db_index=True)
    doc_total = models.DecimalField("합계금액", max_digits=19, decimal_places=2, default=0)
    currency = models.CharField(max_length=10, blank=True)
    buyer_name = models.CharField("구매담당", max_length=100, blank=True)
    comments = models.TextField("비고", blank=True)
    sap_updated_at = models.DateTimeField("SAP 수정 시각", null=True, blank=True)
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-doc_date", "-doc_num"]
        verbose_name = "발주"
        verbose_name_plural = "발주"

    def __str__(self):
        return f"PO {self.doc_num}"

    def snapshot(self):
        """확인 당시와 비교할 발주 핵심 내용."""
        def num(v):
            return f"{Decimal(str(v)).normalize():f}"

        due = self.doc_due_date
        return {
            "doc_due_date": due.isoformat() if hasattr(due, "isoformat") else str(due),
            "doc_total": num(self.doc_total),
            "lines": [
                [ln.line_num, ln.item_code, num(ln.quantity), num(ln.price), ln.ship_date.isoformat() if ln.ship_date else None]
                for ln in self.lines.order_by("line_num")
            ],
        }


class PurchaseOrderLine(models.Model):
    po = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name="lines")
    line_num = models.IntegerField("줄 번호")  # POR1.LineNum
    item_code = models.CharField("품목코드", max_length=50, db_index=True)
    description = models.CharField("품목명", max_length=200, blank=True)  # POR1.Dscription
    quantity = models.DecimalField("수량", max_digits=19, decimal_places=4)
    open_qty = models.DecimalField("미납 잔량", max_digits=19, decimal_places=4)
    price = models.DecimalField("단가", max_digits=19, decimal_places=4)
    line_total = models.DecimalField("금액", max_digits=19, decimal_places=2)
    unit = models.CharField("단위", max_length=20, blank=True)
    ship_date = models.DateField("줄 납기일", null=True, blank=True)
    line_open = models.BooleanField("미결", default=True)

    class Meta:
        ordering = ["po", "line_num"]
        constraints = [models.UniqueConstraint(fields=["po", "line_num"], name="uniq_po_line")]


class WorkOrder(models.Model):
    class Status(models.TextChoices):
        PLANNED = "planned", "계획"
        RELEASED = "released", "진행"
        CLOSED = "closed", "완료"
        CANCELED = "canceled", "취소"

    doc_entry = models.IntegerField("SAP 문서번호", primary_key=True)  # OWOR.DocEntry
    doc_num = models.IntegerField("작업지시번호", db_index=True)
    partner = models.ForeignKey(
        BusinessPartner, null=True, blank=True, on_delete=models.PROTECT, related_name="work_orders", db_column="card_code"
    )
    item_code = models.CharField("품목코드", max_length=50)
    item_name = models.CharField("품목명", max_length=200, blank=True)
    planned_qty = models.DecimalField("지시 수량", max_digits=19, decimal_places=4)
    completed_qty = models.DecimalField("완료 수량", max_digits=19, decimal_places=4, default=0)
    start_date = models.DateField("시작일", null=True, blank=True)
    due_date = models.DateField("납기일", null=True, blank=True, db_index=True)
    status = models.CharField("상태", max_length=10, choices=Status.choices, db_index=True)
    sap_updated_at = models.DateTimeField(null=True, blank=True)
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_date", "doc_num"]
        verbose_name = "작업지시"
        verbose_name_plural = "작업지시"


class SyncRun(models.Model):
    """동기화 1회 기록."""

    started_at = models.DateTimeField(db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=20)
    success = models.BooleanField(default=False)
    full = models.BooleanField("전체 복사", default=False)
    counts = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-started_at"]
        verbose_name = "연동 기록"
        verbose_name_plural = "연동 기록"


class SyncWatermark(models.Model):
    """표마다 마지막으로 가져온 SAP 수정일."""

    entity = models.CharField(max_length=30, primary_key=True)
    value = models.DateTimeField()


class GoodsReceipt(models.Model):
    """SAP 입고(OPDN). 납품서를 자동으로 '입고 완료'로 바꾸는 데 씀."""

    doc_entry = models.IntegerField("SAP 문서번호", primary_key=True)  # OPDN.DocEntry
    doc_num = models.IntegerField("입고번호", db_index=True)  # OPDN.DocNum
    partner_code = models.CharField("거래처코드", max_length=50, db_index=True)  # OPDN.CardCode
    doc_date = models.DateField("입고일", db_index=True)
    num_at_card = models.CharField("거래처 참조번호", max_length=100, blank=True, db_index=True)  # OPDN.NumAtCard
    canceled = models.BooleanField("취소", default=False)  # CANCELED = Y(취소됨) 또는 C(취소 문서)
    sap_updated_at = models.DateTimeField(null=True, blank=True)
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-doc_date", "-doc_entry"]
        verbose_name = "SAP 입고"
        verbose_name_plural = "SAP 입고"

    def __str__(self):
        return f"입고 {self.doc_num}"


class GoodsReceiptLine(models.Model):
    receipt = models.ForeignKey(GoodsReceipt, on_delete=models.CASCADE, related_name="lines")
    line_num = models.IntegerField()  # PDN1.LineNum
    base_entry = models.IntegerField("발주 SAP 문서번호", null=True, blank=True, db_index=True)  # PDN1.BaseEntry (BaseType=22)
    base_line = models.IntegerField("발주 줄", null=True, blank=True)  # PDN1.BaseLine
    item_code = models.CharField(max_length=50, blank=True)
    quantity = models.DecimalField(max_digits=19, decimal_places=4)

    class Meta:
        ordering = ["receipt", "line_num"]
        constraints = [models.UniqueConstraint(fields=["receipt", "line_num"], name="uniq_grpo_line")]


class GoodsReturn(models.Model):
    """SAP 구매 반품(ORPD). 구매담당 반품확인 화면, 업체 평가의 불량률(반품 수량 ÷ 입고 수량)에 씀."""

    doc_entry = models.IntegerField("SAP 문서번호", primary_key=True)  # ORPD.DocEntry
    doc_num = models.IntegerField("반품번호", db_index=True)
    partner_code = models.CharField("거래처코드", max_length=50, db_index=True)
    partner_name = models.CharField("거래처명", max_length=200, blank=True)  # ORPD.CardName
    doc_date = models.DateField("반품일", db_index=True)
    num_at_card = models.CharField("거래처 참조번호", max_length=100, blank=True)  # ORPD.NumAtCard
    comments = models.TextField("비고", blank=True)  # ORPD.Comments
    doc_total = models.DecimalField("합계", max_digits=19, decimal_places=4, default=0)  # ORPD.DocTotal
    currency = models.CharField("통화", max_length=10, blank=True)  # ORPD.DocCur
    buyer_name = models.CharField("구매 담당자", max_length=100, blank=True)  # ORPD.SlpCode → OSLP.SlpName
    created_by_name = models.CharField("작성자", max_length=100, blank=True)  # ORPD.UserSign → OUSR.U_NAME
    canceled = models.BooleanField("취소", default=False)
    sap_updated_at = models.DateTimeField(null=True, blank=True)
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-doc_date", "-doc_entry"]
        verbose_name = "SAP 구매 반품"
        verbose_name_plural = "SAP 구매 반품"

    @property
    def handler(self):
        """반품담당자: 반품 문서의 구매 담당자, 없으면 ERP에서 문서를 만든 사람."""
        return self.buyer_name or self.created_by_name


class GoodsReturnLine(models.Model):
    ret = models.ForeignKey(GoodsReturn, on_delete=models.CASCADE, related_name="lines")
    line_num = models.IntegerField()
    item_code = models.CharField(max_length=50, blank=True)
    description = models.CharField("품목명", max_length=200, blank=True)  # RPD1.Dscription
    quantity = models.DecimalField(max_digits=19, decimal_places=4)
    unit = models.CharField("단위", max_length=20, blank=True)  # RPD1.unitMsr
    price = models.DecimalField("단가", max_digits=19, decimal_places=4, default=0)  # RPD1.Price
    line_total = models.DecimalField("금액", max_digits=19, decimal_places=4, default=0)  # RPD1.LineTotal
    base_type = models.IntegerField("원본 문서 종류", null=True, blank=True)  # RPD1.BaseType (20 = 입고, 22 = 발주)
    base_entry = models.IntegerField("원본 SAP 문서번호", null=True, blank=True, db_index=True)  # RPD1.BaseEntry
    base_line = models.IntegerField("원본 줄", null=True, blank=True)  # RPD1.BaseLine

    class Meta:
        ordering = ["ret", "line_num"]
        constraints = [models.UniqueConstraint(fields=["ret", "line_num"], name="uniq_return_line")]
