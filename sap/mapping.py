"""SAP 열 이름 → 새 SCM 복사본 표 항목 변환."""

from datetime import date, datetime, time
from decimal import Decimal

from django.utils import timezone

from .models import PurchaseOrder, WorkOrder


def _dec(v):
    return Decimal(str(v)) if v is not None else Decimal("0")


def _date(v):
    if v is None or isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, datetime):
        return v.date()
    return date.fromisoformat(str(v)[:10])


def sap_timestamp(update_date, update_ts=None):
    """SAP UpdateDate(날짜) + UpdateTS(HHMMSS 정수) → aware datetime."""
    d = _date(update_date)
    if d is None:
        return None
    t = time(0, 0)
    if update_ts not in (None, ""):
        s = f"{int(update_ts):06d}"
        try:
            t = time(int(s[0:2]), int(s[2:4]), int(s[4:6]))
        except ValueError:
            pass
    return timezone.make_aware(datetime.combine(d, t))


def _yes(v):
    return str(v or "").upper() == "Y"


def partner_fields(r):
    group = r.get("GroupCode")
    return r["CardCode"], {
        "card_name": r.get("CardName") or r["CardCode"],
        "group_code": group,
        "active": not _yes(r.get("frozenFor")) and r.get("validFor", "Y") != "N",
        "phone": r.get("Phone1") or "",
        "sap_updated_at": sap_timestamp(r.get("UpdateDate"), r.get("UpdateTS")),
    }


def item_fields(r):
    return r["ItemCode"], {
        "item_name": r.get("ItemName") or r["ItemCode"],
        "spec": r.get("U_Spec") or "",
        "unit": r.get("BuyUnitMsr") or "",
        "active": not _yes(r.get("frozenFor")) and r.get("validFor", "Y") != "N",
        "sap_updated_at": sap_timestamp(r.get("UpdateDate"), r.get("UpdateTS")),
    }


def po_status(r):
    if _yes(r.get("CANCELED")):
        return PurchaseOrder.Status.CANCELED
    if r.get("DocStatus") == "C":
        return PurchaseOrder.Status.CLOSED
    return PurchaseOrder.Status.OPEN


def po_fields(r):
    return int(r["DocEntry"]), {
        "doc_num": int(r["DocNum"]),
        "partner_id": r["CardCode"],
        "doc_date": _date(r["DocDate"]),
        "doc_due_date": _date(r["DocDueDate"]),
        "status": po_status(r),
        "doc_total": _dec(r.get("DocTotal")),
        "currency": r.get("DocCur") or "",
        "buyer_name": r.get("SlpName") or "",
        "comments": r.get("Comments") or "",
        "sap_updated_at": sap_timestamp(r.get("UpdateDate"), r.get("UpdateTS")),
    }


def po_line_fields(r):
    return {
        "line_num": int(r["LineNum"]),
        "item_code": r.get("ItemCode") or "",
        "description": r.get("Dscription") or "",
        "quantity": _dec(r.get("Quantity")),
        "open_qty": _dec(r.get("OpenQty")),
        "price": _dec(r.get("Price")),
        "line_total": _dec(r.get("LineTotal")),
        "unit": r.get("unitMsr") or "",
        "ship_date": _date(r.get("ShipDate")),
        "line_open": r.get("LineStatus", "O") != "C",
    }


WO_STATUS = {
    "P": WorkOrder.Status.PLANNED,
    "R": WorkOrder.Status.RELEASED,
    "L": WorkOrder.Status.CLOSED,
    "C": WorkOrder.Status.CANCELED,
}


def wo_fields(r):
    return int(r["DocEntry"]), {
        "doc_num": int(r["DocNum"]),
        "partner_id": r.get("U_Vendor") or None,
        "item_code": r.get("ItemCode") or "",
        "item_name": r.get("ProdName") or "",
        "planned_qty": _dec(r.get("PlannedQty")),
        "completed_qty": _dec(r.get("CmpltQty")),
        "start_date": _date(r.get("StartDate")),
        "due_date": _date(r.get("DueDate")),
        "status": WO_STATUS.get(r.get("Status"), WorkOrder.Status.PLANNED),
        "sap_updated_at": sap_timestamp(r.get("UpdateDate"), r.get("UpdateTS")),
    }


PO_OBJECT_TYPE = 22  # PDN1.BaseType: 22 = 발주(OPOR)


def receipt_fields(r):
    return int(r["DocEntry"]), {
        "doc_num": int(r["DocNum"]),
        "partner_code": r.get("CardCode") or "",
        "doc_date": _date(r["DocDate"]),
        "num_at_card": (r.get("NumAtCard") or "").strip()[:100],
        "canceled": str(r.get("CANCELED") or "N").upper() in ("Y", "C"),
        "sap_updated_at": sap_timestamp(r.get("UpdateDate"), r.get("UpdateTS")),
    }


def receipt_line_fields(r):
    from_po = r.get("BaseType") is not None and int(r["BaseType"]) == PO_OBJECT_TYPE
    return int(r["LineNum"]), {
        "base_entry": int(r["BaseEntry"]) if from_po and r.get("BaseEntry") is not None else None,
        "base_line": int(r["BaseLine"]) if from_po and r.get("BaseLine") is not None else None,
        "item_code": r.get("ItemCode") or "",
        "quantity": _dec(r.get("Quantity")),
    }


def _int_or_none(v):
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def return_fields(r):
    return int(r["DocEntry"]), {
        "doc_num": int(r["DocNum"]),
        "partner_code": r.get("CardCode") or "",
        "partner_name": (r.get("CardName") or "")[:200],
        "doc_date": _date(r["DocDate"]),
        "num_at_card": (r.get("NumAtCard") or "").strip()[:100],
        "comments": r.get("Comments") or "",
        "doc_total": _dec(r.get("DocTotal")),
        "currency": r.get("DocCur") or "",
        # SlpCode -1 = "담당자 없음"
        "buyer_name": "" if _int_or_none(r.get("SlpCode")) in (None, -1) else (r.get("SlpName") or "")[:100],
        "created_by_name": (r.get("U_NAME") or "")[:100],
        "canceled": str(r.get("CANCELED") or "N").upper() in ("Y", "C"),
        "sap_updated_at": sap_timestamp(r.get("UpdateDate"), r.get("UpdateTS")),
    }


def return_line_fields(r):
    base_type = _int_or_none(r.get("BaseType"))
    has_base = base_type is not None and base_type > 0
    return int(r["LineNum"]), {
        "item_code": r.get("ItemCode") or "",
        "description": (r.get("Dscription") or "")[:200],
        "quantity": _dec(r.get("Quantity")),
        "unit": (r.get("unitMsr") or "")[:20],
        "price": _dec(r.get("Price")),
        "line_total": _dec(r.get("LineTotal")),
        "base_type": base_type if has_base else None,
        "base_entry": _int_or_none(r.get("BaseEntry")) if has_base else None,
        "base_line": _int_or_none(r.get("BaseLine")) if has_base else None,
    }
