"""업체 평가: 납기 준수율, 불량률, 단가 인상률 → 점수와 등급.

자체 DB의 ERP 복사본(발주, 입고, 구매 반품)과 발주 확인 기록만 읽습니다.

- 납기 준수율: 기간 안에 납기(줄 납기, 없으면 발주 납기)가 든 발주 줄 중, 납기일까지 발주 수량만큼 입고된 줄의 비율.
  아직 납기 전인 줄은 빼고, 입고 없이 닫힌 줄(남은 수량 취소)도 뺍니다. 취소된 발주는 뺍니다.
- 불량률: 기간 안 구매 반품 수량 ÷ 기간 안 입고 수량.
- 단가 인상률: 단가변동 화면(analysis.services.price_changes)과 같은 기준의 변동 건별 변동률 평균.
  변동이 없으면 0%로 봅니다. 두 화면의 숫자가 같게 나오도록 계산을 따로 두지 않습니다.
- 점수(100점) = 납기 50 + 품질 30 + 단가 20. 자료가 없는 항목은 빼고 나머지로 100점 환산.
  품질: 불량률 0%면 30점, DEFECT_ZERO_AT% 이상이면 0점. 단가: 인상률 0% 이하면 20점, PRICE_ZERO_AT% 이상이면 0점.
- 등급: A 90점 이상, B 80, C 70, D 그 아래.
- 시정조치(NCR) 건수는 참고로 함께 보여 주고 점수에는 넣지 않습니다.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db.models import Min, Sum
from django.db.models.functions import Coalesce

from analysis.services import price_changes
from orders.models import PoConfirmation
from sap.models import BusinessPartner, GoodsReceiptLine, GoodsReturnLine, PurchaseOrder, PurchaseOrderLine

ZERO = Decimal("0")
WEIGHTS = {"delivery": 50, "quality": 30, "price": 20}
DEFECT_ZERO_AT = 5.0  # 불량률(%)이 이 값 이상이면 품질 0점
PRICE_ZERO_AT = 10.0  # 평균 인상률(%)이 이 값 이상이면 단가 0점
GRADES = [(90, "A"), (80, "B"), (70, "C"), (0, "D")]


@dataclass
class LineResult:
    po_doc_num: int
    po_doc_entry: int
    item_code: str
    item_name: str
    quantity: Decimal
    due: date
    received_by_due: Decimal
    received_total: Decimal
    done_date: date | None  # 다 들어온 날 (아직이면 None)
    on_time: bool

    @property
    def days_late(self):
        if self.on_time:
            return 0
        end = self.done_date or date.today()
        return (end - self.due).days


@dataclass
class VendorScore:
    code: str
    name: str
    lines: list = field(default_factory=list, repr=False)
    due_lines: int = 0
    on_time_lines: int = 0
    received_qty: Decimal = ZERO
    returned_qty: Decimal = ZERO
    price_changes: list = field(default_factory=list, repr=False)
    confirm_days: float | None = None
    orders: int = 0
    ncr_count: int = 0  # 기간 안에 발행한 시정조치(NCR) 수 (취소 제외). 점수에는 넣지 않고 참고로 보여 줌

    @property
    def on_time_rate(self):
        return self.on_time_lines / self.due_lines * 100 if self.due_lines else None

    @property
    def defect_rate(self):
        return float(self.returned_qty / self.received_qty * 100) if self.received_qty else None

    @property
    def defect_ppm(self):
        return round(float(self.returned_qty / self.received_qty) * 1_000_000) if self.received_qty else None

    @property
    def price_rate(self):
        """단가 변동률 평균(%). 변동이 없으면 0."""
        if not self.price_changes:
            return 0.0
        return sum(c.rate for c in self.price_changes) / len(self.price_changes)

    @property
    def price_ups(self):
        return sum(1 for c in self.price_changes if c.up)

    def parts(self):
        out = {}
        if self.on_time_rate is not None:
            out["delivery"] = WEIGHTS["delivery"] * self.on_time_rate / 100
        if self.defect_rate is not None:
            out["quality"] = WEIGHTS["quality"] * max(0.0, 1 - self.defect_rate / DEFECT_ZERO_AT)
        if self.orders or self.price_changes:
            out["price"] = WEIGHTS["price"] * max(0.0, 1 - max(self.price_rate, 0.0) / PRICE_ZERO_AT)
        return out

    @property
    def score(self):
        p = self.parts()
        if not p:
            return None
        full = sum(WEIGHTS[k] for k in p)
        return sum(p.values()) / full * 100

    @property
    def grade(self):
        s = self.score
        if s is None:
            return "-"
        return next(g for cut, g in GRADES if s >= cut)


def _line_results(date_from, date_to, today, partner=""):
    """기간 안에 납기가 든(오늘 전) 발주 줄의 납기 준수 판정."""
    last = min(date_to, today)
    qs = (PurchaseOrderLine.objects.exclude(po__status=PurchaseOrder.Status.CANCELED)
          .annotate(due=Coalesce("ship_date", "po__doc_due_date"))
          .filter(due__gte=date_from, due__lte=last)
          .values("po_id", "po__doc_num", "po__partner_id", "line_num", "item_code", "description", "quantity",
                  "line_open", "due"))
    if partner:
        qs = qs.filter(po__partner_id=partner)
    rows = list(qs)
    receipts = defaultdict(list)
    entries = {r["po_id"] for r in rows}
    if entries:
        for gl in (GoodsReceiptLine.objects.filter(base_entry__in=entries, receipt__canceled=False)
                   .values("base_entry", "base_line", "quantity", "receipt__doc_date")):
            receipts[(gl["base_entry"], gl["base_line"])].append((gl["receipt__doc_date"], gl["quantity"]))
    out = defaultdict(list)
    for r in rows:
        got = sorted(receipts.get((r["po_id"], r["line_num"]), []))
        total = sum((q for _, q in got), ZERO)
        if not got and not r["line_open"]:
            continue  # 입고 없이 닫힌 줄 = 남은 수량 취소
        if r["due"] >= today and total < r["quantity"]:
            continue  # 납기 당일이고 아직 다 안 들어옴 → 판정 보류
        by_due = sum((q for d, q in got if d <= r["due"]), ZERO)
        need = r["quantity"]
        done, run = None, ZERO
        for d, q in got:
            run += q
            if run >= need:
                done = d
                break
        if done is None and not r["line_open"] and got:
            done = got[-1][0]  # 일부만 받고 닫음 → 마지막 입고일에 끝난 것으로
            need = total
        out[r["po__partner_id"]].append(LineResult(
            po_doc_num=r["po__doc_num"], po_doc_entry=r["po_id"], item_code=r["item_code"],
            item_name=r["description"], quantity=r["quantity"], due=r["due"], received_by_due=by_due,
            received_total=total, done_date=done, on_time=by_due >= need,
        ))
    return out


def evaluate(date_from, date_to, today=None, partner=""):
    """업체별 평가. 점수 높은 순."""
    today = today or date.today()
    lines = _line_results(date_from, date_to, today, partner)

    rec = (GoodsReceiptLine.objects.filter(receipt__canceled=False, receipt__doc_date__range=(date_from, date_to))
           .values("receipt__partner_code").annotate(q=Sum("quantity")))
    ret = (GoodsReturnLine.objects.filter(ret__canceled=False, ret__doc_date__range=(date_from, date_to))
           .values("ret__partner_code").annotate(q=Sum("quantity")))
    if partner:
        rec, ret = rec.filter(receipt__partner_code=partner), ret.filter(ret__partner_code=partner)
    received = {r["receipt__partner_code"]: r["q"] for r in rec}
    returned = {r["ret__partner_code"]: r["q"] for r in ret}

    changes = defaultdict(list)
    for c in price_changes(date_from, date_to, partner=partner):
        changes[c.partner_code].append(c)

    pos = PurchaseOrder.objects.exclude(status=PurchaseOrder.Status.CANCELED).filter(doc_date__range=(date_from, date_to))
    if partner:
        pos = pos.filter(partner_id=partner)
    orders = defaultdict(int)
    for code in pos.values_list("partner_id", flat=True):
        orders[code] += 1
    first = (PoConfirmation.objects.filter(po__in=pos).values("po_id", "po__partner_id", "po__doc_date")
             .annotate(first=Min("confirmed_at")))
    waits = defaultdict(list)
    for f in first:
        waits[f["po__partner_id"]].append((f["first"].date() - f["po__doc_date"]).days)

    from quality.models import Ncr

    ncr_qs = Ncr.objects.exclude(status=Ncr.Status.CANCELED).filter(found_date__range=(date_from, date_to))
    if partner:
        ncr_qs = ncr_qs.filter(partner_id=partner)
    ncrs = defaultdict(int)
    for code in ncr_qs.values_list("partner_id", flat=True):
        ncrs[code] += 1

    codes = set(lines) | set(received) | set(changes) | set(orders)
    names = dict(BusinessPartner.objects.filter(card_code__in=codes).values_list("card_code", "card_name"))
    out = []
    for code in codes:
        v = VendorScore(code=code, name=names.get(code, code), lines=lines.get(code, []))
        v.due_lines = len(v.lines)
        v.on_time_lines = sum(1 for ln in v.lines if ln.on_time)
        v.received_qty = received.get(code) or ZERO
        v.returned_qty = returned.get(code) or ZERO
        v.price_changes = changes.get(code, [])
        v.orders = orders.get(code, 0)
        v.ncr_count = ncrs.get(code, 0)
        w = waits.get(code)
        v.confirm_days = sum(w) / len(w) if w else None
        if v.due_lines or v.received_qty or v.orders:
            out.append(v)
    out.sort(key=lambda v: (v.score is None, -(v.score or 0), v.name))
    return out


def returns_detail(code, date_from, date_to):
    return list(GoodsReturnLine.objects.filter(ret__partner_code=code, ret__canceled=False,
                                               ret__doc_date__range=(date_from, date_to))
                .select_related("ret").order_by("-ret__doc_date"))


SORTS = {
    "score": lambda v: v.score if v.score is not None else -1,
    "name": lambda v: v.name,
    "ontime": lambda v: v.on_time_rate if v.on_time_rate is not None else -1,
    "defect": lambda v: v.defect_rate if v.defect_rate is not None else -1,
    "price": lambda v: v.price_rate,
    "confirm": lambda v: v.confirm_days if v.confirm_days is not None else -1,
}


def sort_rows(rows, sort):
    name, desc = sort.lstrip("-"), sort.startswith("-")
    if name not in SORTS:
        name, desc = "score", True
    return sorted(rows, key=SORTS[name], reverse=desc)
