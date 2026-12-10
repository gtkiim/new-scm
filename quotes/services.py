from django.core.exceptions import PermissionDenied
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone

from accounts.models import Role

from .models import Rfq, RfqVendor


def scoped_rfqs(user):
    qs = Rfq.objects.all()
    if user.role == Role.PURCHASER:
        return qs
    if user.role == Role.VENDOR:
        return qs.filter(vendors__partner_id__in=user.partner_codes).distinct()
    return qs.none()


def with_counts(qs):
    return qs.annotate(
        vendor_total=Count("vendors", distinct=True),
        vendor_replied=Count("vendors", filter=~Q(vendors__status=RfqVendor.Status.WAITING), distinct=True),
        vendor_waiting=Count("vendors", filter=Q(vendors__status=RfqVendor.Status.WAITING), distinct=True),
        file_count=Count("files", distinct=True),
    )


def waiting_vendor_exists(partner_codes=None):
    sub = RfqVendor.objects.filter(rfq=OuterRef("pk"), status=RfqVendor.Status.WAITING)
    if partner_codes is not None:
        sub = sub.filter(partner_id__in=partner_codes)
    return Exists(sub)


def overdue_filter(qs, partner_codes=None):
    today = timezone.localdate()
    return qs.filter(status=Rfq.Status.OPEN, reply_due__lt=today).filter(waiting_vendor_exists(partner_codes))


def my_vendor_rows(user, rfq):
    return list(rfq.vendors.filter(partner_id__in=user.partner_codes).select_related("partner"))


def ensure_open(rfq):
    if rfq.is_locked:
        raise PermissionDenied("완료된 견적문의는 고칠 수 없습니다.")


def compare(rfq):
    """견적 비교표. 회신한 업체만, 총액이 낮은 순.

    돌려주는 값: {"vendors": [업체 회신...], "rows": [{"line": 품목 줄, "cells": [{"price", "amount", "best"}...]}],
                 "best_amount": 최저 총액}
    업체별 값: rank(총액 순위), gap(최저 대비 %), fastest(납기 가장 짧음)
    """
    from decimal import Decimal

    vendors = sorted(
        [v for v in rfq.vendors.select_related("partner").prefetch_related("line_prices") if v.status == RfqVendor.Status.REPLIED],
        key=lambda v: (v.amount is None, v.amount or 0, v.partner.card_name),
    )
    if not vendors:
        return None
    amounts = [v.amount for v in vendors if v.amount is not None]
    best = min(amounts) if amounts else None
    leads = [v.lead_days for v in vendors if v.lead_days]
    fastest = min(leads) if leads else None
    for i, v in enumerate(vendors):
        v.rank = i + 1 if v.amount is not None else None
        v.gap = ((v.amount - best) / best * 100) if best and v.amount is not None else None
        v.is_best = best is not None and v.amount == best
        v.fastest = fastest is not None and v.lead_days == fastest
        v.prices = {p.line_no: p.price for p in v.line_prices.all()}
    rows = []
    any_price = any(v.prices for v in vendors)
    if any_price:
        for ln in rfq.lines.all():
            ps = [v.prices.get(ln.line_no) for v in vendors]
            have = [p for p in ps if p is not None]
            low = min(have) if have else None
            rows.append({"line": ln, "cells": [
                {"price": p, "amount": (p * ln.quantity) if p is not None else None, "best": p is not None and p == low and len(have) > 1}
                for p in ps
            ]})
    return {"vendors": vendors, "rows": rows, "best_amount": best, "selected": next((v for v in vendors if v.selected), None),
            "zero": Decimal("0")}
