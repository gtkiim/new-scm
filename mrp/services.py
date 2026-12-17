"""구매 MRP 계산.

생산오더번호 MRP는 1의 상위품목 대신 생산오더 자재 목록(WOR1)의 남은 양을 씀 (order_rows). 상위품목 재고 차감은 없음.

1. 상위품목: 같은 품목이 여러 줄이면 필요일이 빠른 줄부터 상위품목 재고를 먼저 빼고, 남은 부족분만 전개
2. BOM 전개(한 단계): 하위 소요량 = 전개 수량 × BOM 수량 ÷ BOM 기준 수량
3. 하위품목별 합계. 품목 마스터 계획 데이터 탭의 조달방법이 구매 MRP는 '구매', 생산 MRP는 '생산'인 품목만 대상
   (다른 품목은 계산 내역에만 표시)
   : 부족분 = 소요량 - 재고(전체 창고) - 미입고 발주
4. 부족하면 발주 수량 = 부족분을 정수로 올림 → MOQ보다 작으면 MOQ → 주문 배수가 있으면 배수로 올림
5. 필요일 = 그 품목을 쓰는 상위품목 중 가장 빠른 필요일, 발주 마감일 = 필요일 - 제작기간

SAP는 읽기만 합니다.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal

from django.db import transaction
from django.utils import timezone

from sap.models import BusinessPartner
from sap.sources import get_source

from .models import MrpLine, MrpPlan

ZERO = Decimal("0")


def dec(v):
    if v in (None, ""):
        return ZERO
    return Decimal(str(v))


def ceil_int(v: Decimal) -> Decimal:
    return v.to_integral_value(rounding=ROUND_CEILING)


def order_quantity(shortage: Decimal, moq: Decimal, multiple: Decimal) -> Decimal:
    if shortage <= 0:
        return ZERO
    qty = ceil_int(shortage)
    if moq > 0 and qty < moq:
        qty = moq
    if multiple > 0:
        qty = ceil_int(qty / multiple) * multiple
    return qty


@dataclass
class DemandIn:
    item_code: str
    quantity: Decimal
    need_date: date
    key: object = None  # 결과를 되돌려 줄 때 쓰는 값 (줄 번호 등)


@dataclass
class DemandOut:
    key: object
    item_code: str
    item_name: str = ""
    unit: str = ""
    on_hand_used: Decimal = ZERO
    net_qty: Decimal = ZERO
    has_bom: bool = True


@dataclass
class ComponentOut:
    item_code: str
    item_name: str = ""
    unit: str = ""
    gross_qty: Decimal = ZERO
    on_hand: Decimal = ZERO
    on_order: Decimal = ZERO
    shortage: Decimal = ZERO
    moq: Decimal = ZERO
    multiple: Decimal = ZERO
    order_qty: Decimal = ZERO
    vendor_code: str = ""
    lead_days: int | None = None
    need_date: date | None = None
    order_by: date | None = None
    price: Decimal = ZERO
    in_sap: bool = True
    in_scope: bool = True
    sources: list = field(default_factory=list)


METHOD = {MrpPlan.Kind.PURCHASE: "B", MrpPlan.Kind.PRODUCTION: "M", MrpPlan.Kind.ORDER: "M"}

# 생산오더 상태: P 계획, R 릴리즈만 MRP에 넣을 수 있음 (L 마감, C 취소는 안 됨)
OPEN_ORDER = {"P": "계획", "R": "릴리즈"}
CLOSED_ORDER = {"L": "마감", "C": "취소"}


def order_remaining(row) -> Decimal:
    """생산오더의 남은 수량 = 계획수량 - 완료수량."""
    return max(dec(row.get("PlannedQty")) - dec(row.get("CmpltQty")), ZERO)


def order_due(row):
    """생산오더 완료예정일 (HANA는 datetime으로 올 수 있음)."""
    v = row.get("DueDate")
    return v.date() if hasattr(v, "date") and callable(v.date) else v


def order_problem(num, row):
    """생산오더를 MRP에 넣을 수 없는 이유 (넣을 수 있으면 None)."""
    if row is None:
        return f"생산오더번호 {num}이(가) ERP에 없습니다"
    status = (row.get("Status") or "").upper()
    if status not in OPEN_ORDER:
        return f"생산오더 {num}은(는) {CLOSED_ORDER.get(status, status or '알 수 없는')} 상태입니다"
    if order_remaining(row) <= 0:
        return f"생산오더 {num}은(는) 남은 수량이 없습니다"
    return None


def read_orders(doc_nums, source=None) -> dict:
    """ERP 생산오더를 번호로 읽음: {번호: OWOR 행}. 읽지 못하면 예외를 그대로 올림."""
    own = source is None
    if own:
        source = get_source()
    try:
        return {int(r["DocNum"]): r for r in source.production_orders(sorted({int(n) for n in doc_nums}))}
    finally:
        if own:
            source.close()


def order_parent(num):
    return f"생산오더 {num}"


def order_rows(demands, orders, order_lines):
    """생산오더번호 MRP: 오더 자재 목록(WOR1)을 calculate()가 쓰는 BOM 행 모양으로 바꿈.

    상위품목 = '생산오더 번호', BOM 기준 수량 = 오더의 남은 수량, 하위 수량 = 자재별 (계획 - 출고) 수량.
    그래서 필요수량이 남은 수량과 같으면 아직 출고 안 된 자재 양 그대로, 다르면 그 비율만큼 계산됨.
    """
    by_entry = {}
    for ln in order_lines:
        by_entry.setdefault(int(ln["DocEntry"]), []).append(ln)
    inputs, bom_rows, done = [], [], set()
    for d in demands:
        parent = order_parent(d.order_num)
        inputs.append(DemandIn(parent, d.quantity, d.need_date, key=d.pk))
        o = orders.get(d.order_num)
        if o is None or parent in done:
            continue
        done.add(parent)
        remaining = order_remaining(o)
        if remaining <= 0:
            continue
        for ln in by_entry.get(int(o["DocEntry"]), []):
            rest = dec(ln.get("PlannedQty")) - dec(ln.get("IssuedQty"))
            if rest > 0 and ln.get("ItemCode"):
                bom_rows.append({"Father": parent, "Qauntity": remaining, "Code": ln["ItemCode"], "Quantity": rest})
    return inputs, bom_rows


def calculate(demands: list[DemandIn], bom_rows: list[dict], planning_rows: list[dict], kind=MrpPlan.Kind.PURCHASE):
    """SAP 행(dict)만 받아 계산하는 순수 함수. (상위품목 결과, 하위품목 결과) 를 돌려줌."""
    plan = {r["ItemCode"]: r for r in planning_rows}
    boms = {}
    for r in bom_rows:
        boms.setdefault(r["Father"], []).append(r)

    # 1. 상위품목 재고 먼저 차감 (같은 품목은 필요일 빠른 줄부터)
    stock_left = {code: max(dec(plan.get(code, {}).get("OnHand")), ZERO) for code in {d.item_code for d in demands}}
    outs = []
    for d in sorted(demands, key=lambda x: (x.need_date, str(x.key))):
        p = plan.get(d.item_code, {})
        use = min(stock_left[d.item_code], d.quantity)
        stock_left[d.item_code] -= use
        outs.append(DemandOut(
            key=d.key, item_code=d.item_code, item_name=p.get("ItemName") or "", unit=p.get("InvntryUom") or "",
            on_hand_used=use, net_qty=d.quantity - use, has_bom=d.item_code in boms,
        ))
    by_key = {o.key: o for o in outs}

    # 2~3. 전개와 하위품목 합계
    comps: dict[str, ComponentOut] = {}
    for d in demands:
        o = by_key[d.key]
        if o.net_qty <= 0 or not o.has_bom:
            continue
        for r in boms[d.item_code]:
            base = dec(r.get("Qauntity")) or Decimal("1")
            need = o.net_qty * dec(r.get("Quantity")) / base
            if need <= 0:
                continue
            c = comps.setdefault(r["Code"], ComponentOut(item_code=r["Code"]))
            c.gross_qty += need
            c.need_date = min(c.need_date, d.need_date) if c.need_date else d.need_date
            c.sources.append({"parent": d.item_code, "qty": f"{round(need, 4).normalize():f}", "need_date": d.need_date.isoformat()})

    for code, c in comps.items():
        p = plan.get(code)
        c.in_sap = p is not None
        p = p or {}
        c.item_name = p.get("ItemName") or ""
        c.unit = p.get("InvntryUom") or p.get("BuyUnitMsr") or ""
        c.on_hand = dec(p.get("OnHand"))
        c.on_order = dec(p.get("OnOrder"))
        c.moq = dec(p.get("U_MrpMoq"))
        c.multiple = dec(p.get("U_MrpMultiple"))
        c.price = dec(p.get("U_MrpPrice"))
        c.vendor_code = (p.get("U_MrpVendor") or "").strip()
        lead = p.get("U_MrpLead")
        c.lead_days = int(dec(lead)) if lead not in (None, "") else None
        # 품목 마스터 계획 데이터 탭의 조달방법이 구매 MRP는 '구매'(B), 생산 MRP는 '생산'(M)인 품목만 대상
        c.in_scope = (p.get("PrcrmntMtd") or "").upper() == METHOD[kind]
        c.shortage = c.gross_qty - max(c.on_hand, ZERO) - max(c.on_order, ZERO)
        c.order_qty = order_quantity(c.shortage, c.moq, c.multiple) if c.in_scope else ZERO
        if c.need_date:
            c.order_by = c.need_date - timedelta(days=c.lead_days or 0)
    return outs, sorted(comps.values(), key=lambda c: c.item_code)


def run_plan(plan: MrpPlan, source=None) -> MrpPlan:
    """SAP에서 BOM과 품목 값을 지금 읽어 계산하고 결과를 저장. 고친 수량·업체는 계산값으로 되돌아감."""
    demands = list(plan.demands.all())
    inputs = [DemandIn(d.item_code, d.quantity, d.need_date, key=d.pk) for d in demands]
    own = source is None
    try:
        if own:
            source = get_source()
        if plan.is_order:
            orders = read_orders([d.order_num for d in demands if d.order_num], source)
            lines = list(source.production_order_lines([int(o["DocEntry"]) for o in orders.values()]))
            inputs, bom_rows = order_rows(demands, orders, lines)
            codes = {r["Code"] for r in bom_rows}
        else:
            parents = sorted({d.item_code for d in demands})
            bom_rows = list(source.boms(parents))
            codes = set(parents) | {r["Code"] for r in bom_rows}
        planning_rows = list(source.item_planning(sorted(codes)))
    except Exception as exc:
        plan.calc_error = f"ERP에서 읽지 못했습니다: {type(exc).__name__}: {exc}"
        plan.save(update_fields=["calc_error"])
        return plan
    finally:
        if own and source is not None:
            source.close()

    outs, comps = calculate(inputs, bom_rows, planning_rows, plan.kind)
    partners = set(BusinessPartner.objects.filter(card_code__in={c.vendor_code for c in comps if c.vendor_code})
                   .values_list("card_code", flat=True))
    by_pk = {o.key: o for o in outs}
    with transaction.atomic():
        for d in demands:
            o = by_pk[d.pk]
            d.item_name = o.item_name or d.item_name
            d.unit = o.unit or d.unit
            d.on_hand, d.net_qty, d.has_bom = o.on_hand_used, o.net_qty, o.has_bom
            d.save()
        plan.lines.all().delete()
        MrpLine.objects.bulk_create([
            MrpLine(
                plan=plan, item_code=c.item_code, item_name=c.item_name, unit=c.unit, gross_qty=c.gross_qty,
                on_hand=c.on_hand, on_order=c.on_order, shortage=c.shortage, moq=c.moq, multiple=c.multiple,
                suggested_qty=c.order_qty, order_qty=c.order_qty, default_vendor_code="" if plan.is_production else c.vendor_code,
                vendor_id=c.vendor_code if c.vendor_code in partners and not plan.is_production else None, lead_days=c.lead_days,
                need_date=c.need_date, order_by=c.order_by, price=c.price, sources=c.sources, in_scope=c.in_scope,
            )
            for c in comps
        ])
        plan.calculated_at = timezone.now()
        plan.calc_error = ""
        plan.save(update_fields=["calculated_at", "calc_error"])
    return plan


def draft_groups(plan: MrpPlan):
    """발주 수량이 있는 줄을 업체별로 묶음. 업체 없는 줄은 맨 뒤 '업체 미지정'."""
    today = timezone.localdate()
    groups = {}
    for ln in plan.lines.filter(order_qty__gt=0).select_related("vendor").order_by("order_by", "item_code"):
        key = ln.vendor_id or ""
        g = groups.setdefault(key, {"vendor": ln.vendor, "lines": [], "total": ZERO, "late": 0, "earliest": None})
        ln.late = ln.is_late(today)
        g["lines"].append(ln)
        g["total"] += ln.amount
        g["late"] += ln.late
        if ln.order_by and (g["earliest"] is None or ln.order_by < g["earliest"]):
            g["earliest"] = ln.order_by
    return sorted(groups.values(), key=lambda g: (g["vendor"] is None, g["earliest"] or date.max,
                                                    g["vendor"].card_name if g["vendor"] else ""))


def warnings(plan: MrpPlan):
    out = []
    no_bom = [d.item_code for d in plan.demands.all() if not d.has_bom and d.net_qty > 0]
    if plan.is_order:
        no_bom = [str(d.order_num) for d in plan.demands.all() if not d.has_bom]
        if no_bom:
            out.append(f"남은 자재가 없거나 ERP에서 찾지 못한 생산오더: {', '.join(no_bom)}. 이 오더는 계산하지 않았습니다.")
        no_bom = []
    if no_bom:
        out.append(f"BOM이 없는 상위품목: {', '.join(no_bom)}. 이 품목은 전개하지 않았습니다.")
    lines = list(plan.lines.filter(order_qty__gt=0))
    no_vendor = [ln.item_code for ln in lines if not ln.vendor_id]
    if no_vendor and not plan.is_production:  # 생산 MRP는 사내 생산이라 업체가 없음
        out.append(f"기본 공급업체가 없는 품목 {len(no_vendor)}개: {', '.join(no_vendor[:10])}"
                   f"{' 등' if len(no_vendor) > 10 else ''}. 초안에서 업체를 골라 주세요.")
    no_lead = [ln.item_code for ln in lines if ln.lead_days is None]
    if no_lead:
        out.append(f"제작기간이 없는 품목 {len(no_lead)}개는 필요일을 발주 마감일로 보았습니다: {', '.join(no_lead[:10])}")
    return out


# ── 자동 발주 제안 ──
#
# 사람이 상위품목을 넣지 않아도, 조달방법이 '구매'인 품목 전체를 보고
#   하루 사용량 = 최근 N일 사용량(출고) ÷ N
#   안전재고   = 품목 마스터 최소 재고(MinLevel), 없으면 하루 사용량 × 안전 일수
#   발주점     = 하루 사용량 × 제작기간 + 안전재고
#   재고 + 미입고 발주가 발주점 이하이면
#   목표 재고  = 하루 사용량 × (제작기간 + 확보 일수) + 안전재고
#   발주 수량  = 목표 재고 - (재고 + 미입고) → MOQ·주문 배수 반영
#   필요일     = 오늘 + (재고 + 미입고 - 안전재고) ÷ 하루 사용량 (재고가 안전재고까지 떨어지는 날)
#   발주 마감일 = 필요일 - 제작기간

AUTO_DEFAULTS = {"usage_days": 90, "cover_days": 14, "safety_days": 7}


@dataclass
class AutoOut:
    item_code: str
    item_name: str = ""
    unit: str = ""
    daily: Decimal = ZERO
    safety: Decimal = ZERO
    target: Decimal = ZERO
    on_hand: Decimal = ZERO
    on_order: Decimal = ZERO
    shortage: Decimal = ZERO
    moq: Decimal = ZERO
    multiple: Decimal = ZERO
    order_qty: Decimal = ZERO
    vendor_code: str = ""
    lead_days: int | None = None
    need_date: date | None = None
    order_by: date | None = None
    price: Decimal = ZERO
    usage: Decimal = ZERO


def auto_calculate(items: list[dict], usage_rows: list[dict], today: date, usage_days=90, cover_days=14, safety_days=7):
    """SAP 행만 받아 계산하는 순수 함수. 발주가 필요한 품목만 돌려줌."""
    usage = {}
    for r in usage_rows:
        usage[r["ItemCode"]] = usage.get(r["ItemCode"], ZERO) + dec(r.get("Qty"))
    out = []
    for p in items:
        code = p["ItemCode"]
        used = max(usage.get(code, ZERO), ZERO)
        daily = used / Decimal(usage_days) if usage_days else ZERO
        min_level = dec(p.get("MinLevel"))
        safety = min_level if min_level > 0 else daily * Decimal(safety_days)
        lead_raw = p.get("U_MrpLead")
        lead = int(dec(lead_raw)) if lead_raw not in (None, "") else None
        on_hand, on_order = dec(p.get("OnHand")), dec(p.get("OnOrder"))
        available = max(on_hand, ZERO) + max(on_order, ZERO)
        reorder = daily * Decimal(lead or 0) + safety
        if daily <= 0 and safety <= 0:
            continue
        if available > reorder:
            continue
        target = daily * Decimal((lead or 0) + cover_days) + safety
        shortage = target - available
        qty = order_quantity(shortage, dec(p.get("U_MrpMoq")), dec(p.get("U_MrpMultiple")))
        if qty <= 0:
            continue
        if daily > 0:
            days_left = int(max(available - safety, ZERO) / daily)
            need = today + timedelta(days=days_left)
        else:
            need = today
        out.append(AutoOut(
            item_code=code, item_name=p.get("ItemName") or "", unit=p.get("InvntryUom") or p.get("BuyUnitMsr") or "",
            daily=daily, safety=safety, target=target, on_hand=on_hand, on_order=on_order, shortage=shortage,
            moq=dec(p.get("U_MrpMoq")), multiple=dec(p.get("U_MrpMultiple")), order_qty=qty,
            vendor_code=(p.get("U_MrpVendor") or "").strip(), lead_days=lead, need_date=need,
            order_by=need - timedelta(days=lead or 0), price=dec(p.get("U_MrpPrice")), usage=used,
        ))
    return sorted(out, key=lambda c: (c.order_by, c.item_code))


def auto_params(plan):
    return {**AUTO_DEFAULTS, **(plan.params or {})}


def run_auto(plan: MrpPlan, source=None) -> MrpPlan:
    """ERP에서 구매 품목과 사용량을 지금 읽어 자동 발주 제안을 다시 만듦."""
    prm = auto_params(plan)
    today = timezone.localdate()
    own = source is None
    try:
        if own:
            source = get_source()
        items = list(source.purchase_items())
        usage_rows = list(source.item_usage(today - timedelta(days=prm["usage_days"]), today))
    except Exception as exc:
        plan.calc_error = f"ERP에서 읽지 못했습니다: {type(exc).__name__}: {exc}"
        plan.save(update_fields=["calc_error"])
        return plan
    finally:
        if own and source is not None:
            source.close()
    rows = auto_calculate(items, usage_rows, today, prm["usage_days"], prm["cover_days"], prm["safety_days"])
    partners = set(BusinessPartner.objects.filter(card_code__in={c.vendor_code for c in rows if c.vendor_code})
                   .values_list("card_code", flat=True))
    with transaction.atomic():
        plan.lines.all().delete()
        MrpLine.objects.bulk_create([
            MrpLine(
                plan=plan, item_code=c.item_code, item_name=c.item_name, unit=c.unit, gross_qty=c.target,
                on_hand=c.on_hand, on_order=c.on_order, shortage=c.shortage, moq=c.moq, multiple=c.multiple,
                suggested_qty=c.order_qty, order_qty=c.order_qty, default_vendor_code=c.vendor_code,
                vendor_id=c.vendor_code if c.vendor_code in partners else None, lead_days=c.lead_days,
                need_date=c.need_date, order_by=c.order_by, price=c.price, in_scope=True,
                daily_usage=c.daily, safety_stock=c.safety,
                sources=[{"parent": f"최근 {prm['usage_days']}일 사용", "qty": f"{round(c.usage, 2).normalize():f}",
                          "need_date": c.need_date.isoformat()}],
            )
            for c in rows
        ])
        plan.calculated_at = timezone.now()
        plan.calc_error = ""
        plan.save(update_fields=["calculated_at", "calc_error"])
    return plan


def recalc(plan, source=None):
    return run_auto(plan, source) if plan.is_auto else run_plan(plan, source)


def create_daily_auto(today=None, source=None):
    """매일 한 번: 자동 발주 제안을 새로 만듦. 어제까지 만든 자동 제안 중 아무도 손대지 않은 '작성 중'은 지움.
    만든 계획(또는 None)을 돌려줌."""
    from accounts.models import Role, User

    today = today or timezone.localdate()
    owner = (User.objects.filter(is_active=True, role=Role.ADMIN).order_by("pk").first()
             or User.objects.filter(is_active=True, role=Role.PURCHASER).order_by("pk").first())
    if owner is None:
        return None
    title = f"{today:%Y-%m-%d} 자동 발주 제안"
    if MrpPlan.objects.filter(kind=MrpPlan.Kind.AUTO, title=title).exists():
        return None
    stale = MrpPlan.objects.filter(kind=MrpPlan.Kind.AUTO, status=MrpPlan.Status.DRAFT, params__daily=True,
                                   created_at__date__lt=today).exclude(lines__edited=True)
    stale.delete()
    plan = MrpPlan.objects.create(kind=MrpPlan.Kind.AUTO, number=MrpPlan.next_number(MrpPlan.Kind.AUTO), title=title,
                                  created_by=owner, params={**AUTO_DEFAULTS, "daily": True})
    return run_auto(plan, source)


# ── 승인 ──

def approval_required():
    from accounts.models import Role, User

    return User.objects.filter(is_active=True, can_approve=True).exclude(role__in=[Role.VENDOR, Role.PRODUCTION]).exists()


def can_decide(user, plan):
    return plan.status == MrpPlan.Status.REQUESTED and user.can_approve and not user.is_vendor and not user.is_production
