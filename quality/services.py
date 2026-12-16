from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db.models import Q, Sum
from django.utils import timezone

from accounts.models import Role
from sap.models import GoodsReturn

from .models import Ncr

OPEN = (Ncr.Status.ISSUED, Ncr.Status.REPLIED)


def scoped_ncrs(user):
    qs = Ncr.objects.select_related("partner", "created_by")
    if user.role == Role.PURCHASER:
        return qs
    if user.role == Role.VENDOR:
        return qs.filter(partner_id__in=user.partner_codes)
    return qs.none()


def ensure_open(ncr):
    if ncr.is_locked:
        raise PermissionDenied("종결되거나 취소된 NCR은 고칠 수 없습니다.")


def returning_q():
    """반품 처리가 아직 안 끝난 NCR (반품 보냄, ERP 연결, 대체품 입고·대금 차감 중 하나라도 남음)."""
    left = Q(returned_at__isnull=True) | Q(sap_return_num__isnull=True)
    left |= Q(disposition=Ncr.Disposition.REPLACE) & (Q(replaced_qty__lte=0) | Q(replaced_qty__lt=_return_qty_expr()))
    left |= Q(disposition=Ncr.Disposition.CREDIT, credit_amount__isnull=True)
    return Q(status__in=OPEN, disposition__in=Ncr.RETURNS) & left


def _return_qty_expr():
    from django.db.models import F
    from django.db.models.functions import Coalesce

    return Coalesce(F("return_qty"), F("defect_qty"))


def filter_tab(qs, tab):
    today = timezone.localdate()
    if tab == "waiting":
        return qs.filter(status=Ncr.Status.ISSUED)
    if tab == "overdue":
        return qs.filter(status=Ncr.Status.ISSUED, reply_due__lt=today)
    if tab == "replied":
        return qs.filter(status=Ncr.Status.REPLIED)
    if tab == "returning":
        return qs.filter(returning_q())
    if tab == "closed":
        return qs.filter(status=Ncr.Status.CLOSED)
    if tab == "canceled":
        return qs.filter(status=Ncr.Status.CANCELED)
    if tab == "all":
        return qs
    return qs.filter(status__in=OPEN)


def return_candidates(ncr):
    """이 NCR에 연결할 만한 ERP 구매 반품: 같은 업체, 발견일 60일 전부터, 품목코드가 있으면 그 품목이 든 반품.
    이미 연결한 반품은 늘 넣습니다. 각 반품에 qty(이 품목 반품 수량)를 붙입니다."""
    qs = GoodsReturn.objects.filter(partner_code=ncr.partner_id, canceled=False,
                                    doc_date__gte=ncr.found_date - timedelta(days=60))
    line_q = Q()
    if ncr.item_code:
        qs = qs.filter(lines__item_code=ncr.item_code)
        line_q = Q(lines__item_code=ncr.item_code)
    qs = qs.annotate(qty=Sum("lines__quantity", filter=line_q) if ncr.item_code else Sum("lines__quantity"))
    out = list(qs.distinct().order_by("-doc_date", "-doc_entry")[:30])
    if ncr.sap_return_entry and all(r.doc_entry != ncr.sap_return_entry for r in out):
        cur = GoodsReturn.objects.filter(doc_entry=ncr.sap_return_entry).annotate(qty=Sum("lines__quantity")).first()
        if cur:
            out.insert(0, cur)
    return out


def ncrs_for_return(doc_entry):
    return list(Ncr.objects.filter(sap_return_entry=doc_entry).order_by("number"))


def counts(user):
    """첫 화면용 숫자."""
    qs = scoped_ncrs(user)
    today = timezone.localdate()
    return {
        "waiting": qs.filter(status=Ncr.Status.ISSUED).count(),
        "overdue": qs.filter(status=Ncr.Status.ISSUED, reply_due__lt=today).count(),
        "replied": qs.filter(status=Ncr.Status.REPLIED).count(),
        "returning": qs.filter(returning_q()).count(),
    }
