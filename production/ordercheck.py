"""ERP 릴리즈 생산오더와 MES 작업지시(P_WO) 맞춰 보기. 둘 다 읽기만 함.

MES 작업지시의 DOCENTRY = ERP 생산오더 DocEntry. 조립 오더(품목 등록정보 조립 칸)는 MES에 안 들어가므로 뺌.
- ERP 릴리즈인데 MES에 없음
- ERP 릴리즈인데 MES는 완료(MES_WO_DONE_STATUS)
- MES 진행 중인데 ERP는 릴리즈가 아님(계획·종료·취소)
- 수량 다름 (ERP 계획수량 ≠ MES 지시수량, 참고용)
"""

from decimal import Decimal

from django.conf import settings
from django.utils import timezone

SAP_STATUS = {"P": "계획", "R": "릴리즈", "L": "종료", "C": "취소"}


def enabled():
    return settings.MES_ORDER_CHECK


def _dec(v):
    try:
        return Decimal(str(v if v is not None else 0))
    except Exception:
        return Decimal(0)


def mes_orders(released_entries):
    """MES 작업지시 중 ERP 번호(DOCENTRY)가 있는 것: 진행 중인 것 + 릴리즈 오더에 해당하는 것."""
    if settings.SAP_SOURCE == "mock" and not settings.MES["HOST"]:
        return _mock_mes(released_entries)
    from .mes.mssql import connect, q, rows

    c = settings.MES
    t = q(settings.MES_WO_TABLE)
    done = [s.strip() for s in settings.MES_WO_DONE_STATUS.split(",") if s.strip()]
    low = min(released_entries) if released_entries else 0
    marks = ", ".join(["%s"] * len(done)) or "''"
    sql = (f"SELECT [WO_NO] AS wo_no, [DOCENTRY] AS doc_entry, [ITEM_CD] AS item_code, [ORD_QTY] AS qty, "
           f"[ORD_STATUS] AS status FROM {t} WHERE [DOCENTRY] IS NOT NULL "
           f"AND ([ORD_STATUS] NOT IN ({marks}) OR [DOCENTRY] >= %s)")
    conn = connect(c)
    try:
        return rows(conn, sql, (*done, low))
    finally:
        conn.close()


def _mock_mes(released):
    """테스트 데이터: 릴리즈 오더 대부분을 MES에 두고, 하나는 빼고·하나는 완료·하나는 수량 다르게, 진행 중 하나 더."""
    out = []
    for i, e in enumerate(sorted(released)):
        if i == 0:
            continue  # MES에 없음
        out.append({"wo_no": str(30000 + i), "doc_entry": e, "item_code": "", "qty": None,
                    "status": "060" if i == 1 else "030", "_qty_delta": 1 if i == 2 else 0})
    out.append({"wo_no": "39999", "doc_entry": 7002, "item_code": "", "qty": None, "status": "020"})
    return out


def run(source=None):
    """비교해서 OrderCheck 한 줄을 남기고 돌려줌. 오류도 남김(화면에 표시)."""
    from mrp.assembly import assembly_items
    from sap.sources import get_source

    from .models import OrderCheck

    chk = OrderCheck(checked_at=timezone.now())
    own = source is None
    try:
        s = source or get_source()
        try:
            released = [o for o in s.open_production_orders() if o.get("Status") == "R"]
            codes = sorted({o["ItemCode"] for o in released if o.get("ItemCode")})
            asm = assembly_items(s.item_property_flags(codes)) if codes else set()
            released = [o for o in released if o.get("ItemCode") not in asm]
            by_entry = {int(o["DocEntry"]): o for o in released}
            mes = mes_orders(set(by_entry))
            for m in mes:  # 테스트 데이터만: 수량을 ERP에서 채움
                if m.get("qty") is None and int(m["doc_entry"]) in by_entry:
                    m["qty"] = _dec(by_entry[int(m["doc_entry"])].get("PlannedQty")) + m.pop("_qty_delta", 0)
            done = {x.strip() for x in settings.MES_WO_DONE_STATUS.split(",") if x.strip()}
            mes_by = {}
            for m in mes:
                mes_by.setdefault(int(m["doc_entry"]), []).append(m)
            open_mes = [m for m in mes if str(m.get("status") or "").strip() not in done]
            other = sorted({int(m["doc_entry"]) for m in open_mes} - set(by_entry))
            others = {int(o["DocEntry"]): o for o in s.production_orders_by_entry(other)} if other else {}
        finally:
            if own:
                s.close()
    except Exception as exc:
        chk.error = f"{type(exc).__name__}: {str(exc)[:300]}"
        chk.save()
        return chk

    def row(o, m=None):
        return {"doc_entry": int(o["DocEntry"]) if o else int(m["doc_entry"]), "doc_num": o.get("DocNum") if o else None,
                "item_code": (o or {}).get("ItemCode") or (m or {}).get("item_code") or "",
                "item_name": (o or {}).get("ProdName") or "", "sap_qty": float(_dec((o or {}).get("PlannedQty"))) if o else None,
                "sap_status": SAP_STATUS.get((o or {}).get("Status"), (o or {}).get("Status") or "ERP에 없음"),
                "wo_no": (m or {}).get("wo_no") or "", "mes_qty": float(_dec(m.get("qty"))) if m else None,
                "mes_status": str((m or {}).get("status") or "").strip()}

    for e, o in sorted(by_entry.items()):
        ms = mes_by.get(e) or []
        if not ms:
            chk.missing_in_mes.append(row(o))
            continue
        live = [m for m in ms if str(m.get("status") or "").strip() not in done]
        if not live:
            chk.done_in_mes.append(row(o, ms[0]))
        mq = sum((_dec(m.get("qty")) for m in ms), Decimal(0))
        if mq != _dec(o.get("PlannedQty")):
            r = row(o, ms[0])
            r["mes_qty"] = float(mq)
            chk.qty_diff.append(r)
    for e in other:
        for m in [m for m in open_mes if int(m["doc_entry"]) == e]:
            chk.extra_in_mes.append(row(others.get(e), m))
    chk.sap_released = len(by_entry)
    chk.mes_open = len({int(m["doc_entry"]) for m in open_mes})
    chk.save()
    OrderCheck.objects.filter(checked_at__lt=chk.checked_at - timezone.timedelta(days=7)).delete()
    return chk


def latest():
    from .models import OrderCheck

    return OrderCheck.objects.order_by("-checked_at").first()
