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
