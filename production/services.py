"""생산실적 집계: 기간 안의 실적을 품목별로 더하고, 품종(품목 등록정보)으로 거르고, 기간 단위(일·주·월)로 나눈다."""

from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from mrp.assembly import NO_KIND, item_kinds, property_names
from sap.sources import get_source as get_sap

from . import mes

ZERO = Decimal(0)

SPLITS = [("", "합계만"), ("day", "일별"), ("week", "주별"), ("month", "월별")]
SORTS = [("-qty", "생산수량 많은 순"), ("qty", "생산수량 적은 순"), ("kind", "품종별"), ("code", "품목코드 순"), ("name", "품목명 순")]
MAX_BUCKETS = 62  # 기간을 나눠 볼 때 칸 수 한도


def bucket_of(d: date, split: str) -> date:
    if split == "week":
        return d - timedelta(days=d.weekday())  # 그 주 월요일
    if split == "month":
        return d.replace(day=1)
    return d


def buckets(date_from: date, date_to: date, split: str):
    """기간 안의 칸 (시작일, 이름). 나누지 않으면 []."""
    if not split:
        return []
    out, cur = [], bucket_of(date_from, split)
    while cur <= date_to:
        if split == "day":
            out.append((cur, cur.strftime("%m/%d")))
            cur += timedelta(days=1)
        elif split == "week":
            out.append((cur, f"{max(cur, date_from):%m/%d}~"))
            cur += timedelta(days=7)
        else:
            out.append((cur, cur.strftime("%Y-%m")))
            cur = (cur.replace(day=28) + timedelta(days=4)).replace(day=1)
    return out


@dataclass
class ItemRow:
    item_code: str
    item_name: str
    unit: str = ""
    qty: Decimal = ZERO
    days: set = field(default_factory=set)  # 실적이 있는 날
    by_bucket: dict = field(default_factory=dict)
    kinds: list = field(default_factory=list)
    group: str = ""
    cells: list = field(default_factory=list)
    share: float = 0.0

    @property
    def kind(self):
        return self.kinds[0] if self.kinds else NO_KIND

    @property
    def work_days(self):
        return len(self.days)


def aggregate(records, split=""):
    """MES 실적 행 → {품목코드: ItemRow}."""
    items = OrderedDict()
    for r in records:
        code = (r.get("item_code") or "").strip()
        if not code:
            continue
        it = items.get(code)
        if it is None:
            it = items[code] = ItemRow(item_code=code, item_name=r.get("item_name") or "", unit=r.get("unit") or "")
        q = Decimal(r.get("qty") or 0)
        it.qty += q
        d = r["work_date"]
        it.days.add(d)
        if split:
            b = bucket_of(d, split)
            it.by_bucket[b] = it.by_bucket.get(b, ZERO) + q
        if not it.item_name and r.get("item_name"):
            it.item_name = r["item_name"]
    return items


SORT_KEYS = {
    "-qty": lambda r: (-r.qty, r.item_code),
    "qty": lambda r: (r.qty, r.item_code),
    "code": lambda r: r.item_code,
    "name": lambda r: (r.item_name, r.item_code),
}


def select(items, kinds_selected=(), sort="-qty"):
    """품종으로 거르고 정렬. 고른 품종이 여럿이면 품목에 켜진 품종 중 하나라도 맞으면 보임.
    품종별 정렬에서는 고른 품종 중 첫 번째로 맞는 것(안 골랐으면 대표 품종)으로 묶음."""
    chosen = list(kinds_selected)
    rows = []
    for it in items.values():
        mine = it.kinds or [NO_KIND]
        if chosen:
            hit = [k for k in chosen if k in mine]
            if not hit:
                continue
            it.group = hit[0]
        else:
            it.group = it.kind
        rows.append(it)
    if sort == "kind":
        order = {k: i for i, k in enumerate(chosen)}
        rows.sort(key=lambda r: (r.group == NO_KIND, order.get(r.group, len(order)), r.group, -r.qty, r.item_code))
    else:
        rows.sort(key=SORT_KEYS.get(sort, SORT_KEYS["-qty"]))
    return rows


@dataclass
class Report:
    date_from: date
    date_to: date
    rows: list
    kind_names: list  # 품목 마스터에서 이름을 붙인 품종 (번호 순)
    kind_counts: dict  # {품종: 기간 안 실적이 있는 품목 수}
    columns: list  # [(시작일, 이름)]
    total: Decimal
    col_totals: list
    groups: list  # 품종별 정렬일 때 [(품종, 품목 수, 수량)]
    source_label: str
    error: str = ""
    too_many_columns: bool = False


def load(date_from, date_to, kinds_selected=(), sort="-qty", split="", source=None, sap=None):
    """실적을 읽어 Report로. 읽기 오류는 error에 담고 빈 표를 돌려줌."""
    error, records = "", []
    try:
        src = source or mes.get_source()
        try:
            records = list(src.results(date_from, date_to))
        finally:
            if source is None:
                src.close()
    except mes.MesNotConfigured as exc:
        error = str(exc)
    except Exception as exc:  # 접속 오류 등
        error = f"생산실적을 읽지 못했습니다: {type(exc).__name__}"

    cols = buckets(date_from, date_to, split)
    too_many = len(cols) > MAX_BUCKETS
    if too_many:
        split, cols = "", []
    items = aggregate(records, split)

    kind_names = []
    if items or not error:
        try:
            s = sap or get_sap()
            try:
                props = s.item_properties()
                kind_names = [n for _, n in sorted(property_names(props).items())]
                flags = s.item_property_flags(list(items)) if items else {}
                # MES에 품목명·단위가 없으면 ERP 품목 마스터 값으로 채움
                missing = [c for c, it in items.items() if not it.item_name or not it.unit]
                master = {r["ItemCode"]: r for r in s.item_planning(missing)} if missing else {}
            finally:
                if sap is None:
                    s.close()
            kmap = item_kinds(flags, props)
            for code, it in items.items():
                it.kinds = list(kmap.get(code, []))
                m = master.get(code) or {}
                it.item_name = it.item_name or m.get("ItemName") or ""
                it.unit = it.unit or m.get("InvntryUom") or ""
        except Exception as exc:
            error = error or f"ERP에서 품종(품목 등록정보)을 읽지 못했습니다: {type(exc).__name__}"

    counts = {}
    for it in items.values():
        for k in it.kinds or [NO_KIND]:
            counts[k] = counts.get(k, 0) + 1

    rows = select(items, kinds_selected, sort)
    total = sum((r.qty for r in rows), ZERO)
    for r in rows:
        r.cells = [r.by_bucket.get(b, ZERO) for b, _ in cols]
        r.share = float(r.qty / total * 100) if total else 0.0
    col_totals = [sum((r.cells[i] for r in rows), ZERO) for i in range(len(cols))]
    groups = []
    if sort == "kind":
        for r in rows:
            if not groups or groups[-1][0] != r.group:
                groups.append([r.group, 0, ZERO])
            groups[-1][1] += 1
            groups[-1][2] += r.qty
    return Report(date_from=date_from, date_to=date_to, rows=rows, kind_names=kind_names, kind_counts=counts, columns=cols,
                  total=total, col_totals=col_totals, groups=[tuple(g) for g in groups],
                  source_label=mes.LABELS.get(getattr(source, "name", None) or _source_name(), ""), error=error,
                  too_many_columns=too_many)


def _source_name():
    from django.conf import settings

    return settings.MES_SOURCE
