"""조립가능: SAP 미결 생산오더마다 지금 재고로 몇 개까지 만들 수 있는지.

1. 생산오더(계획·릴리즈)의 남은 수량 = 계획수량 - 완료수량
2. 오더 자재 목록(WOR1)의 남은 양 = 계획량 - 출고량 → 1개당 소요 = 남은 양 / 남은 수량
3. 재고 배정 순서: 납기 우선순위를 넣은 오더가 먼저(숫자가 작을수록 먼저), 나머지는 완료예정일이 빠른 오더부터
4. 오더마다 최대 생산 수량 = min(가용 재고 / 1개당 소요)를 내림, 남은 수량을 넘지 않음.
   만들 수 있는 만큼 쓴 자재는 가용 재고에서 빼고 다음 오더로 넘어감
5. 상태: 남은 수량만큼 모두 가능 = 바로 가능, 0보다 많으면 일부 가능, 0이면 불가능
6. 제외 자재: 구매담당이 오더별로 뺀 자재(AssemblyExclusion)는 그 오더 계산에서 빠지고 재고도 쓰지 않음.
   BOM과 ERP 오더는 그대로. 부족 자재가 모두 빠지면 바로 가능으로 감

재고는 품목 마스터 OnHand(전체 창고). 업체 = 생산오더 외주업체 코드, 없으면 완제품 품목 마스터의 기본 공급업체(SAP_ITEM_VENDOR_FIELD), 둘 다 없으면 사내. 부족 자재에는 SAP 품목 마스터의 재고·구매(미입고 발주)·약정·가용
(= 재고 - 약정 + 구매)도 함께 보여 줌 (계산에는 재고만 씀). 업체는 생산오더의 외주업체 코드(작업지시와 같은 UDF), 없으면 사내.
SAP는 읽기만 합니다.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_FLOOR, Decimal

from sap.models import BusinessPartner
from sap.sources import get_source

from .models import AssemblyExclusion, AssemblyPriority
from .services import ZERO, dec, order_due, order_remaining

READY, PARTIAL, BLOCKED = "ready", "partial", "blocked"
STATES = [(READY, "바로 가능"), (PARTIAL, "일부 가능"), (BLOCKED, "불가능")]
IN_HOUSE = "사내"
NO_KIND = "품종 없음"

# 납기 우선순위 3단계: 긴급 → 우선 → 보통(저장 안 함). 같은 단계 안에서는 납기순
URGENT, HIGH = 1, 2
PRIORITY_CHOICES = [(URGENT, "긴급"), (HIGH, "우선")]
PRIORITY_LABELS = dict(PRIORITY_CHOICES)
PRIORITY_CLASSES = {URGENT: "urgent", HIGH: "high"}
NORMAL_LABEL = "보통"
# 납기 신호등: 남은 날이 14일 넘으면 초록, 14일 이하 노랑, 7일 이하(지난 것 포함) 빨강
DUE_YELLOW_DAYS, DUE_RED_DAYS = 14, 7
DUE_LABELS = {"green": "납기 2주 넘게 남음", "yellow": "납기 2주 이내", "red": "납기 1주 이내"}


def due_signal(due, today):
    if due is None:
        return ""
    left = (due - today).days
    if left <= DUE_RED_DAYS:
        return "red"
    return "yellow" if left <= DUE_YELLOW_DAYS else "green"


@dataclass
class Shortage:
    item_code: str
    item_name: str
    unit: str
    make: bool  # 조달방법이 생산(M)이면 True, 아니면 구매
    per_unit: Decimal
    available: Decimal  # 앞 순서 오더에 배정하고 남은 재고
    need: Decimal  # 남은 수량을 모두 만들 때 필요한 양
    limiting: bool = False  # 이 자재가 최대 생산 수량을 정함
    on_hand: Decimal = ZERO  # 품목 마스터 재고 (전체 창고)
    on_order: Decimal = ZERO  # 구매: 미입고 발주
    committed: Decimal = ZERO  # 약정: 미결 생산오더·판매오더가 잡은 양

    @property
    def sap_available(self):
        """SAP 가용 = 재고 - 약정 + 구매 (품목 마스터 재고 탭과 같은 계산)."""
        return self.on_hand - self.committed + self.on_order

    @property
    def short(self):
        return max(self.need - self.available, ZERO)


@dataclass
class OrderRow:
    doc_num: int
    item_code: str
    item_name: str
    due: date | None
    remaining: Decimal
    vendor_code: str = ""
    vendor_from: str = ""
    is_assembly: bool = False  # 완제품 품목 마스터의 조립 표시 칸(등록정보 64)이 체크됨
    kinds: list = field(default_factory=list)  # 품종: 완제품에 켜진 품목 등록정보 이름들 (기본 이름 '품목 등록정보 N'은 뺌)
    vendor_name: str = IN_HOUSE
    priority: int | None = None  # 1 긴급, 2 우선, 없으면 보통
    seq: int = 0
    max_qty: Decimal = ZERO
    component_count: int = 0
    shortages: list = field(default_factory=list)
    no_lines: bool = False
    excluded: list = field(default_factory=list)  # 이 오더에서 뺀 자재: [(품목코드, 품목명)]

    @property
    def state(self):
        if self.no_lines or self.max_qty <= 0:
            return BLOCKED
        return READY if self.max_qty >= self.remaining else PARTIAL

    @property
    def priority_label(self):
        return PRIORITY_LABELS.get(self.priority, NORMAL_LABEL)

    @property
    def priority_class(self):
        return PRIORITY_CLASSES.get(self.priority, "normal")

    @property
    def kind(self):
        """묶을 때 쓰는 대표 품종 (번호가 가장 작은 등록정보), 없으면 '품종 없음'."""
        return self.kinds[0] if self.kinds else NO_KIND

    def due_signal(self, today):
        return due_signal(self.due, today)

    @property
    def percent(self):
        return int(min(self.max_qty / self.remaining * 100, 100)) if self.remaining > 0 else 0


def _floor(v: Decimal) -> Decimal:
    return v.to_integral_value(rounding=ROUND_FLOOR)


DEFAULT_PROPERTY = re.compile(r"^\s*(품목\s*등록\s*정보|items?\s*property|property)\s*\d*\s*$", re.IGNORECASE)


def assembly_property():
    """'조립' 표시로 쓰는 품목 등록정보 번호 (기본 64, 마지막 칸). 0이면 쓰지 않음."""
    from django.conf import settings

    return int(getattr(settings, "SAP_ASSEMBLY_PROPERTY", 64) or 0)


def property_names(properties):
    """이름을 붙인 등록정보만: {번호: 이름}. ' 품목 등록정보 12'처럼 기본 이름 그대로인 것, 빈 이름,
    조립 표시 칸(assembly_property)은 품종이 아니므로 뺌."""
    skip = assembly_property()
    return {int(n): name.strip() for n, name in properties.items()
            if int(n) != skip and name and name.strip() and not DEFAULT_PROPERTY.match(name)}


def assembly_items(flags):
    """조립 표시 칸이 체크된 품목코드들."""
    skip = assembly_property()
    return {code for code, nums in flags.items() if skip and skip in nums}


def item_kinds(flags, properties):
    """{품목코드: [켜진 등록정보 번호]} → {품목코드: [이름, ...]} (번호 순, 기본 이름은 뺌)."""
    names = property_names(properties)
    return {code: [names[n] for n in sorted(nums) if n in names] for code, nums in flags.items()}


def calculate(orders, lines, planning, priorities=None, vendor_names=None, kinds=None, assembly_codes=(), excluded=None):
    """orders: OWOR 행, lines: WOR1 행, planning: item_planning 행, priorities: {오더번호: 순위},
    excluded: {오더번호: {뺀 자재 품목코드}}. 배정 순서대로 OrderRow 목록."""
    priorities = priorities or {}
    excluded = excluded or {}
    vendor_names = vendor_names or {}
    kinds = kinds or {}
    plan = {r["ItemCode"]: r for r in planning}
    left = {code: dec(r.get("OnHand")) for code, r in plan.items()}
    by_entry = {}
    for ln in lines:
        by_entry.setdefault(int(ln["DocEntry"]), []).append(ln)

    rows = []
    for o in orders:
        remaining = order_remaining(o)
        if remaining <= 0 or (o.get("Status") or "").upper() not in ("P", "R"):
            continue
        # 업체: 생산오더의 외주업체 코드가 있으면 그것, 없으면 완제품 품목 마스터의 기본 공급업체, 둘 다 없으면 사내
        code, src = (o.get("U_Vendor") or "").strip(), "생산오더"
        if not code:
            code, src = (plan.get(o.get("ItemCode") or "", {}).get("U_MrpVendor") or "").strip(), "품목 마스터"
        num = int(o["DocNum"])
        rows.append((o, OrderRow(
            doc_num=num, item_code=o.get("ItemCode") or "", item_name=o.get("ProdName") or "", due=order_due(o),
            remaining=remaining, vendor_code=code, vendor_name=vendor_names.get(code, code) if code else IN_HOUSE,
            vendor_from=src if code else "",
            kinds=list(kinds.get(o.get("ItemCode") or "", [])),
            is_assembly=(o.get("ItemCode") or "") in assembly_codes,
            priority=priorities.get(num),
        )))

    def order_key(pair):
        r = pair[1]
        return (r.priority is None, r.priority or 0, r.due or date.max, r.doc_num)

    out = []
    for seq, (o, row) in enumerate(sorted(rows, key=order_key), start=1):
        row.seq = seq
        need, skip = {}, excluded.get(row.doc_num, set())
        for ln in by_entry.get(int(o["DocEntry"]), []):
            rest = dec(ln.get("PlannedQty")) - dec(ln.get("IssuedQty"))
            code = ln.get("ItemCode")
            if rest > 0 and code:
                if code in skip:
                    if code not in {c for c, _ in row.excluded}:
                        row.excluded.append((code, plan.get(code, {}).get("ItemName") or ""))
                    continue
                need[code] = need.get(code, ZERO) + rest
        row.excluded.sort()
        row.component_count = len(need)
        if not need:
            if row.excluded:  # 남은 자재를 모두 뺐으면 자재 없이 다 만들 수 있음
                row.max_qty = row.remaining
            else:
                row.no_lines = True
            out.append(row)
            continue
        per_unit = {c: q / row.remaining for c, q in need.items()}
        can = {c: _floor(left.get(c, ZERO) / u) if u > 0 else row.remaining for c, u in per_unit.items()}
        row.max_qty = max(min(min(can.values()), row.remaining), ZERO)
        for c, u in per_unit.items():
            avail = left.get(c, ZERO)
            if avail < need[c]:
                p = plan.get(c, {})
                row.shortages.append(Shortage(
                    item_code=c, item_name=p.get("ItemName") or "", unit=p.get("InvntryUom") or "",
                    make=(p.get("PrcrmntMtd") or "").upper() == "M", per_unit=u, available=avail, need=need[c],
                    limiting=can[c] == row.max_qty, on_hand=dec(p.get("OnHand")), on_order=dec(p.get("OnOrder")),
                    committed=dec(p.get("IsCommited")),
                ))
        row.shortages.sort(key=lambda s: (can[s.item_code], s.item_code))
        for c, u in per_unit.items():
            left[c] = max(left.get(c, ZERO) - u * row.max_qty, ZERO)
        out.append(row)
    return out


class Rows(list):
    """calculate 결과 + kind_names(품목 마스터에서 이름을 붙인 등록정보 이름, 번호 순)."""
    kind_names = ()


def load(source=None):
    """SAP에서 읽어 계산. 읽지 못하면 예외를 그대로 올림."""
    own = source is None
    if own:
        source = get_source()
    try:
        orders = list(source.open_production_orders())
        lines = list(source.production_order_lines([int(o["DocEntry"]) for o in orders])) if orders else []
        # 자재와 완제품(업체를 품목 마스터 기본 공급업체로 정할 때)의 품목 마스터
        codes = sorted({ln["ItemCode"] for ln in lines if ln.get("ItemCode")} | {o["ItemCode"] for o in orders if o.get("ItemCode")})
        planning = list(source.item_planning(codes)) if codes else []
        vendor_codes = ({(o.get("U_Vendor") or "").strip() for o in orders}
                        | {(r.get("U_MrpVendor") or "").strip() for r in planning}) - {""}
        names = dict(BusinessPartner.objects.filter(card_code__in=vendor_codes).values_list("card_code", "card_name"))
        fg_codes = sorted({o["ItemCode"] for o in orders if o.get("ItemCode")})
        properties = source.item_properties()
        flags = source.item_property_flags(fg_codes) if fg_codes else {}
        kinds = item_kinds(flags, properties)
        asm_codes = assembly_items(flags)
        missing = sorted(vendor_codes - set(names))
        if missing:  # SCM에 아직 없는 거래처는 ERP에서 이름만 읽음
            names.update({r["CardCode"]: r.get("CardName") or r["CardCode"] for r in source.partners_by_codes(missing)})
    finally:
        if own:
            source.close()
    priorities = dict(AssemblyPriority.objects.values_list("doc_num", "priority"))
    excluded = {}
    for doc, code in AssemblyExclusion.objects.values_list("doc_num", "item_code"):
        excluded.setdefault(doc, set()).add(code)
    rows = Rows(calculate(orders, lines, planning, priorities, names, kinds, asm_codes, excluded))
    rows.kind_names = [name for _, name in sorted(property_names(properties).items())]
    return rows


@dataclass
class KindItem:
    item_code: str
    item_name: str
    unit: str
    make: bool
    on_hand: Decimal
    active: bool
    kinds: list = field(default_factory=list)
    open_orders: int = 0


def load_kinds(source=None):
    """품종 리스트: [{"num", "name", "items": [KindItem]}] (등록정보 번호 순). 이름을 붙인 등록정보만, 품목이 없어도 나옴."""
    own = source is None
    if own:
        source = get_source()
    try:
        names = property_names(source.item_properties())
        items = list(source.property_items(sorted(names))) if names else []
        open_counts = {}
        for o in source.open_production_orders():
            if order_remaining(o) > 0 and o.get("ItemCode"):
                open_counts[o["ItemCode"]] = open_counts.get(o["ItemCode"], 0) + 1
    finally:
        if own:
            source.close()
    kinds = {n: {"num": n, "name": name, "items": []} for n, name in sorted(names.items())}
    for r in items:
        props = [n for n in sorted(r.get("Props") or []) if n in kinds]
        it = KindItem(
            item_code=r.get("ItemCode") or "", item_name=r.get("ItemName") or "", unit=r.get("InvntryUom") or "",
            make=(r.get("PrcrmntMtd") or "").upper() == "M", on_hand=dec(r.get("OnHand")),
            active=(r.get("validFor") or "Y").upper() == "Y" and (r.get("frozenFor") or "N").upper() != "Y",
            kinds=[names[n] for n in props], open_orders=open_counts.get(r.get("ItemCode") or "", 0),
        )
        for n in props:
            kinds[n]["items"].append(it)
    for k in kinds.values():
        k["items"].sort(key=lambda i: i.item_code)
    return list(kinds.values())
