from datetime import timedelta
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from sap.models import PurchaseOrder, PurchaseOrderLine

from .models import PriceContract


def scoped(user):
    qs = PriceContract.objects.select_related("partner", "rfq", "created_by")
    if user.is_vendor:
        return qs.filter(partner_id__in=user.partner_codes)
    return qs


def valid_on(qs, day):
    return qs.filter(valid_from__lte=day, valid_to__gte=day)


def expiring(today, days):
    """오늘 유효하고 days일 안에 끝나는 계약 (같은 업체·품목에 이어지는 새 계약이 있으면 뺌)."""
    qs = valid_on(PriceContract.objects.select_related("partner"), today).filter(valid_to__lte=today + timedelta(days=days))
    out = []
    for c in qs.order_by("valid_to", "partner__card_name"):
        renewed = PriceContract.objects.filter(partner_id=c.partner_id, item_code=c.item_code,
                                               valid_from__gt=c.valid_to).exists()
        if not renewed:
            out.append(c)
    return out


def overlapping(partner_code, item_code, valid_from, valid_to, exclude_pk=None):
    qs = PriceContract.objects.filter(partner_id=partner_code, item_code=item_code,
                                      valid_from__lte=valid_to, valid_to__gte=valid_from)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs


def close_previous(user, partner_code, item_code, valid_from):
    """새 계약이 시작되면 같은 업체·품목의 앞선 계약을 그 전날로 끝냄. 끝낸 계약 수."""
    n = 0
    for c in PriceContract.objects.filter(partner_id=partner_code, item_code=item_code, valid_from__lt=valid_from,
                                          valid_to__gte=valid_from):
        c.valid_to = valid_from - timedelta(days=1)
        c.ended_by, c.ended_at = user, timezone.now()
        c.end_reason = f"새 계약({valid_from:%Y-%m-%d}부터)으로 바뀜"
        c.save(update_fields=["valid_to", "ended_by", "ended_at", "end_reason"])
        n += 1
    return n


def mismatches(date_from, date_to, partner=""):
    """계약 기간에 계약 단가와 다른 단가로 넣은 발주 줄. [(발주 줄, 계약, 차이, 차이율%)]"""
    contracts = PriceContract.objects.filter(valid_from__lte=date_to, valid_to__gte=date_from)
    if partner:
        contracts = contracts.filter(partner_id=partner)
    by_key = {}
    for c in contracts:
        by_key.setdefault((c.partner_id, c.item_code), []).append(c)
    if not by_key:
        return []
    lines = (PurchaseOrderLine.objects.select_related("po", "po__partner")
             .filter(po__doc_date__gte=date_from, po__doc_date__lte=date_to, price__gt=0,
                     item_code__in={k[1] for k in by_key})
             .exclude(po__status=PurchaseOrder.Status.CANCELED)
             .order_by("-po__doc_date", "-po__doc_num", "line_num"))
    out = []
    for ln in lines:
        for c in by_key.get((ln.po.partner_id, ln.item_code), []):
            if c.valid_from <= ln.po.doc_date <= c.valid_to:
                if ln.price != c.price:
                    diff = ln.price - c.price
                    rate = (diff / c.price * 100) if c.price else Decimal("0")
                    out.append((ln, c, diff, rate))
                break
    return out


def search(qs, q):
    if q:
        qs = qs.filter(Q(item_code__icontains=q) | Q(item_name__icontains=q) | Q(partner__card_name__icontains=q)
                       | Q(partner__card_code__icontains=q))
    return qs
