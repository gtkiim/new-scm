from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone

from accounts.models import Role
from accounts.utils import log_activity
from sap.models import PurchaseOrder

from .models import PoConfirmation

UNCONFIRMED = "unconfirmed"


def scoped_orders(user):
    """역할에 맞는 발주만. 공급업체는 서버에서부터 자기 회사 발주만 꺼냄."""
    qs = PurchaseOrder.objects.select_related("partner")
    if user.role == Role.PURCHASER:
        return qs
    if user.role == Role.SUPPLIER:
        return qs.filter(partner_id__in=user.partner_codes)
    return qs.none()


def with_confirm_state(qs):
    current = PoConfirmation.objects.filter(po=OuterRef("pk"), is_current=True)
    return qs.annotate(
        confirm_status=Subquery(current.values("status")[:1]),
        confirmed_at=Subquery(current.values("confirmed_at")[:1]),
    )


def needs_action_q():
    """확인이 필요한 발주: 미결이면서 확인이 없거나, 취소됐거나, 재확인 필요."""
    active = PoConfirmation.objects.filter(
        po=OuterRef("pk"), is_current=True, status=PoConfirmation.Status.CONFIRMED
    )
    return Q(status=PurchaseOrder.Status.OPEN) & ~Exists(active)


def confirm_state_filter(qs, state):
    current = PoConfirmation.objects.filter(po=OuterRef("pk"), is_current=True)
    if state == "confirmed":
        return qs.filter(Exists(current.filter(status=PoConfirmation.Status.CONFIRMED)))
    if state == "needs_reconfirm":
        return qs.filter(Exists(current.filter(status=PoConfirmation.Status.NEEDS_RECONFIRM)))
    if state == UNCONFIRMED:
        return qs.filter(~Exists(current.exclude(status=PoConfirmation.Status.CANCELED)))
    if state == "todo":
        return qs.filter(needs_action_q())
    return qs


def current_confirmation(po):
    return PoConfirmation.objects.filter(po=po, is_current=True).select_related("confirmed_by", "canceled_by").first()


def can_confirm(user, po):
    if user.role != Role.SUPPLIER or po.partner_id not in user.partner_codes:
        return False
    if po.status != PurchaseOrder.Status.OPEN:
        return False
    cur = current_confirmation(po)
    return cur is None or cur.status != PoConfirmation.Status.CONFIRMED


def can_cancel(user, po):
    if user.role != Role.PURCHASER:
        return False
    cur = current_confirmation(po)
    return cur is not None and cur.status != PoConfirmation.Status.CANCELED


@transaction.atomic
def confirm(request, po):
    from accounts.utils import client_ip

    PoConfirmation.objects.filter(po=po, is_current=True).update(is_current=False)
    c = PoConfirmation.objects.create(
        po=po,
        confirmed_by=request.user,
        confirmed_ip=client_ip(request),
        snapshot=po.snapshot(),
    )
    log_activity(request, "po_confirm", f"PO {po.doc_num}", doc_entry=po.doc_entry)
    return c


@transaction.atomic
def cancel(request, po, reason):
    cur = PoConfirmation.objects.select_for_update().get(po=po, is_current=True)
    cur.status = PoConfirmation.Status.CANCELED
    cur.canceled_by = request.user
    cur.canceled_at = timezone.now()
    cur.cancel_reason = reason
    cur.save()
    log_activity(request, "po_confirm_cancel", f"PO {po.doc_num}", doc_entry=po.doc_entry, reason=reason)
    return cur


def flag_changed_orders(pos):
    """동기화로 바뀐 발주 중, 확인 당시와 내용(수량·단가·납기·금액)이 달라진 것을 '재확인 필요'로."""
    if not pos:
        return 0
    by_entry = {p.doc_entry: p for p in pos}
    n = 0
    for c in PoConfirmation.objects.filter(
        po_id__in=list(by_entry), is_current=True, status=PoConfirmation.Status.CONFIRMED
    ):
        po = by_entry[c.po_id]
        if po.status == PurchaseOrder.Status.OPEN and po.snapshot() != c.snapshot:
            c.status = PoConfirmation.Status.NEEDS_RECONFIRM
            c.changed_at = timezone.now()
            c.save(update_fields=["status", "changed_at"])
            log_activity(None, "po_changed_after_confirm", f"PO {po.doc_num}", doc_entry=po.doc_entry)
            n += 1
    return n


def snapshot_diff(old, new):
    """확인 당시와 지금의 차이를 사람이 읽을 문장으로."""
    out = []
    if old.get("doc_due_date") != new.get("doc_due_date"):
        out.append(f"납기일 {old.get('doc_due_date')} → {new.get('doc_due_date')}")
    if old.get("doc_total") != new.get("doc_total"):
        out.append(f"합계금액 {old.get('doc_total')} → {new.get('doc_total')}")
    old_lines = {ln[0]: ln for ln in old.get("lines", [])}
    new_lines = {ln[0]: ln for ln in new.get("lines", [])}
    for num in sorted(set(old_lines) | set(new_lines)):
        a, b = old_lines.get(num), new_lines.get(num)
        if a is None:
            out.append(f"{num + 1}번 줄 추가 ({b[1]})")
        elif b is None:
            out.append(f"{num + 1}번 줄 삭제 ({a[1]})")
        else:
            if a[2] != b[2]:
                out.append(f"{num + 1}번 줄 수량 {a[2]} → {b[2]}")
            if a[3] != b[3]:
                out.append(f"{num + 1}번 줄 단가 {a[3]} → {b[3]}")
            if a[4] != b[4]:
                out.append(f"{num + 1}번 줄 납기 {a[4]} → {b[4]}")
    return out


def week_range(today=None):
    today = today or timezone.localdate()
    end = today + timedelta(days=6 - today.weekday())
    return today, end
