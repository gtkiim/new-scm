"""구매분석: 업체별 기간 구매금액(비교 기간 대비 증감)과 단가변동.

자체 DB의 발주 복사본만 읽는다. 금액은 발주 줄 금액(공급가액, 부가세 제외)의 합이고 기준일은 발주일이다.
취소된 발주는 빼고, 미결·마감 발주는 모두 넣는다.
"""

import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, Q, Sum

from sap.models import PurchaseOrder, PurchaseOrderLine

ZERO = Decimal("0")


# ── 기간 ──────────────────────────────────────────────────────


def _add_months(d, n, end_of_month=False):
    m = d.year * 12 + d.month - 1 + n
    y, mo = divmod(m, 12)
    last = calendar.monthrange(y, mo + 1)[1]
    return date(y, mo + 1, last if end_of_month else min(d.day, last))


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def compare_period(date_from, date_to, mode="prev"):
    """비교 기간.

    - prev(직전 같은 기간): 1일부터 시작하는 기간은 같은 달 수만큼 앞으로(12/1~12/10 → 11/1~11/10,
      10/1~12/31 → 7/1~9/30). 그 밖에는 같은 날 수만큼 바로 앞(12/5~12/18 → 11/21~12/4).
    - year(작년 같은 기간): 12달 앞.
    """
    if mode == "year":
        return _add_months(date_from, -12), _add_months(date_to, -12, end_of_month=_is_month_end(date_to))
    if date_from.day == 1:
        months = (date_to.year - date_from.year) * 12 + date_to.month - date_from.month + 1
        return _add_months(date_from, -months), _add_months(date_to, -months, end_of_month=_is_month_end(date_to))
    days = (date_to - date_from).days + 1
    return date_from - timedelta(days=days), date_from - timedelta(days=1)


def preset_period(key, today):
    """빠른 기간 버튼."""
    first = today.replace(day=1)
    if key == "this_month":
        return first, today
    if key == "last_month":
        prev_end = first - timedelta(days=1)
        return prev_end.replace(day=1), prev_end
    if key == "this_quarter":
        return date(today.year, (today.month - 1) // 3 * 3 + 1, 1), today
    if key == "this_year":
        return date(today.year, 1, 1), today
    # 기본: 최근 3개월(지지난달 1일 ~ 오늘)
    return _add_months(first, -2), today


PRESETS = [("this_month", "이번 달"), ("last_month", "지난 달"), ("last3", "최근 3개월"),
           ("this_quarter", "이번 분기"), ("this_year", "올해")]


# ── 업체별 구매금액 ──────────────────────────────────────────


def _lines():
    return PurchaseOrderLine.objects.exclude(po__status=PurchaseOrder.Status.CANCELED)


def _sum_by_partner(date_from, date_to, q=""):
    qs = _lines().filter(po__doc_date__range=(date_from, date_to))
    if q:
        qs = qs.filter(Q(po__partner__card_name__icontains=q) | Q(po__partner_id__icontains=q))
    rows = qs.values("po__partner_id", "po__partner__card_name", "po__currency").annotate(
        amount=Sum("line_total"), orders=Count("po", distinct=True)
    )
    return {(r["po__partner_id"], r["po__currency"]): r for r in rows}


@dataclass
class SpendRow:
    code: str
    name: str
    currency: str
    amount: Decimal = ZERO
    orders: int = 0
    prev_amount: Decimal = ZERO
    prev_orders: int = 0
    share: float = 0.0

    @property
    def diff(self):
        return self.amount - self.prev_amount

    @property
    def rate(self):
        """증감률(%). 비교 기간에 없던 업체는 None(신규)."""
        if not self.prev_amount:
            return None
        return float(self.diff / self.prev_amount * 100)


@dataclass
class SpendTotal:
    currency: str
    amount: Decimal = ZERO
    orders: int = 0
    prev_amount: Decimal = ZERO
    prev_orders: int = 0
    vendors: int = 0
    rows: list = field(default_factory=list, repr=False)

    diff = SpendRow.diff
    rate = SpendRow.rate


SPEND_SORTS = {
    "name": lambda r: r.name,
    "amount": lambda r: r.amount,
    "prev": lambda r: r.prev_amount,
    "diff": lambda r: r.diff,
    "rate": lambda r: r.rate,
    "orders": lambda r: r.orders,
}


def spend_by_vendor(date_from, date_to, prev_from, prev_to, q="", sort="-amount"):
    """업체(·통화)별 이번 기간과 비교 기간 구매금액. (행 목록, 통화별 합계 목록)"""
    cur = _sum_by_partner(date_from, date_to, q)
    prev = _sum_by_partner(prev_from, prev_to, q)
    rows = []
    for key in set(cur) | set(prev):
        a, b = cur.get(key), prev.get(key)
        src = a or b
        rows.append(SpendRow(
            code=key[0], name=src["po__partner__card_name"], currency=key[1] or "",
            amount=a["amount"] if a else ZERO, orders=a["orders"] if a else 0,
            prev_amount=b["amount"] if b else ZERO, prev_orders=b["orders"] if b else 0,
        ))
    totals = {}
    for r in rows:
        t = totals.setdefault(r.currency, SpendTotal(currency=r.currency))
        t.amount += r.amount
        t.orders += r.orders
        t.prev_amount += r.prev_amount
        t.prev_orders += r.prev_orders
        t.vendors += 1 if r.amount else 0
    for r in rows:
        t = totals[r.currency].amount
        r.share = float(r.amount / t * 100) if t else 0.0
    name, desc = sort.lstrip("-"), sort.startswith("-")
    if name not in SPEND_SORTS:
        name, desc = "amount", True
    rows.sort(key=lambda r: (r.name, r.currency))
    if name == "rate":  # 신규 업체(비교 기간 0원)는 증감률이 없으니 맨 뒤로
        rows = sorted([r for r in rows if r.rate is not None], key=lambda r: r.rate, reverse=desc) + [
            r for r in rows if r.rate is None]
    else:
        rows.sort(key=SPEND_SORTS[name], reverse=desc)
    return rows, sorted(totals.values(), key=lambda t: -t.amount)


# ── 단가변동 ──────────────────────────────────────────────────


@dataclass
class PriceChange:
    partner_code: str
    partner_name: str
    currency: str
    item_code: str
    item_name: str
    unit: str
    old_price: Decimal
    old_date: date
    old_doc_num: int
    old_doc_entry: int
    new_price: Decimal
    new_date: date
    new_doc_num: int
    new_doc_entry: int

    @property
    def diff(self):
        return self.new_price - self.old_price

    @property
    def rate(self):
        return float(self.diff / self.old_price * 100)

    @property
    def up(self):
        return self.new_price > self.old_price


def price_changes(date_from, date_to, partner="", q="", direction=""):
    """기간 안에 단가가 바뀐 발주 줄.

    업체·품목·통화별로 발주일 순서대로 늘어놓고, 바로 앞 발주의 단가와 다르면 변동으로 본다.
    변동일(바뀐 단가로 처음 발주한 날)이 기간 안이면 목록에 넣는다. 기간 시작 전의 발주도 '변경 전'으로 쓴다.
    단가 0(무상) 줄은 건너뛴다.
    """
    qs = _lines().filter(po__doc_date__lte=date_to, price__gt=0)
    if partner:
        qs = qs.filter(po__partner_id=partner)
    if q:
        qs = qs.filter(Q(item_code__icontains=q) | Q(description__icontains=q))
    rows = qs.values_list(
        "po__partner_id", "po__partner__card_name", "po__currency", "item_code", "description", "unit",
        "price", "po__doc_date", "po__doc_num", "po_id",
    ).order_by("po__partner_id", "po__currency", "item_code", "po__doc_date", "po__doc_num", "line_num")
    out = []
    prev_key, prev = None, None
    for r in rows.iterator(chunk_size=5000):
        key = r[0], r[2], r[3]
        if key == prev_key and r[6] != prev[6] and r[7] >= date_from:
            c = PriceChange(
                partner_code=r[0], partner_name=r[1], currency=r[2] or "", item_code=r[3], item_name=r[4] or prev[4],
                unit=r[5], old_price=prev[6], old_date=prev[7], old_doc_num=prev[8], old_doc_entry=prev[9],
                new_price=r[6], new_date=r[7], new_doc_num=r[8], new_doc_entry=r[9],
            )
            if direction == "up" and not c.up or direction == "down" and c.up:
                pass
            else:
                out.append(c)
        prev_key, prev = key, r
    out.sort(key=lambda c: (c.partner_name, c.item_code))
    out.sort(key=lambda c: (c.new_date, c.new_doc_num), reverse=True)
    return out


def price_summary(changes):
    ups = [c.rate for c in changes if c.up]
    downs = [c.rate for c in changes if not c.up]
    return {
        "count": len(changes),
        "up": len(ups), "up_avg": sum(ups) / len(ups) if ups else None,
        "down": len(downs), "down_avg": sum(downs) / len(downs) if downs else None,
        "vendors": len({c.partner_code for c in changes}),
        "items": len({(c.partner_code, c.item_code) for c in changes}),
    }
