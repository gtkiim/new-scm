from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone

from accounts.models import Role
from accounts.utils import log_activity
from sap.models import PurchaseOrder

from sap.models import PurchaseOrderLine

from . import urgency
from .models import Drawing, PoConfirmation, PoUrgency

UNCONFIRMED = "unconfirmed"


def scoped_orders(user):
    """역할에 맞는 발주만. 외주업체는 서버에서부터 자기 회사 발주만 꺼냄."""
    qs = PurchaseOrder.objects.select_related("partner")
    if user.role == Role.PURCHASER:
        return qs
    if user.role == Role.VENDOR:
        return qs.filter(partner_id__in=user.partner_codes)
    return qs.none()


def with_confirm_state(qs):
    current = PoConfirmation.objects.filter(po=OuterRef("pk"), is_current=True)
    return qs.annotate(
        confirm_status=Subquery(current.values("status")[:1]),
        confirmed_at=Subquery(current.values("confirmed_at")[:1]),
    )


def with_urgency(qs):
    """urgency_level: 1=긴급, 2=우선, None=보통"""
    return qs.annotate(urgency_level=Subquery(PoUrgency.objects.filter(po=OuterRef("pk")).values("level")[:1]))


def urgency_of(po):
    return PoUrgency.objects.filter(po=po).values_list("level", flat=True).first()


def urgency_filter(qs, key):
    """key: urgent / high / normal / hot(긴급+우선)"""
    has = PoUrgency.objects.filter(po=OuterRef("pk"))
    if key == "hot":
        return qs.filter(Exists(has))
    if key == "normal":
        return qs.filter(~Exists(has))
    if key in ("urgent", "high"):
        return qs.filter(Exists(has.filter(level=urgency.BY_KEY[key])))
    return qs


def can_set_urgency(user):
    return user.role == Role.PURCHASER


def set_urgency(request, po, level):
    """구매담당이 긴급도를 바꿈. level None이면 보통(행 삭제). SCM에만 저장. 미결 발주면 업체에 알림."""
    old = urgency_of(po)
    if old == level:
        return False
    if level is None:
        PoUrgency.objects.filter(po=po).delete()
    else:
        PoUrgency.objects.update_or_create(
            po=po, defaults={"level": level, "updated_by": request.user, "updated_at": timezone.now()})
    log_activity(request, "po_urgency", f"PO {po.doc_num}", doc_entry=po.doc_entry,
                 before=urgency.label(old), after=urgency.label(level))
    from notify.alerts import po_urgency_changed

    po_urgency_changed(po, level)
    return True


def needs_action_q():
    """외주업체가 수락해야 하는 발주: 미결이면서 확정·거부가 없거나(신규), 취소됐거나, 재수락 필요."""
    done = PoConfirmation.objects.filter(
        po=OuterRef("pk"), is_current=True,
        status__in=[PoConfirmation.Status.CONFIRMED, PoConfirmation.Status.REJECTED],
    )
    return Q(status=PurchaseOrder.Status.OPEN) & ~Exists(done)


def confirm_state_filter(qs, state):
    current = PoConfirmation.objects.filter(po=OuterRef("pk"), is_current=True)
    if state == "confirmed":
        return qs.filter(Exists(current.filter(status=PoConfirmation.Status.CONFIRMED)))
    if state == "needs_reconfirm":
        return qs.filter(Exists(current.filter(status=PoConfirmation.Status.NEEDS_RECONFIRM)))
    if state == "rejected":
        return qs.filter(Exists(current.filter(status=PoConfirmation.Status.REJECTED)))
    if state == UNCONFIRMED:
        return qs.filter(~Exists(current.exclude(status=PoConfirmation.Status.CANCELED)))
    if state == "new":  # 신규(수락대기): 미결이면서 아무 처리도 없음
        return qs.filter(status=PurchaseOrder.Status.OPEN).filter(
            ~Exists(current.exclude(status=PoConfirmation.Status.CANCELED))
        )
    if state == "todo":
        return qs.filter(needs_action_q())
    return qs


def current_confirmation(po):
    return PoConfirmation.objects.filter(po=po, is_current=True).select_related("confirmed_by", "canceled_by").first()


def can_confirm(user, po):
    if user.role != Role.VENDOR or po.partner_id not in user.partner_codes:
        return False
    if po.status != PurchaseOrder.Status.OPEN:
        return False
    cur = current_confirmation(po)
    return cur is None or cur.status != PoConfirmation.Status.CONFIRMED


def can_reject(user, po):
    if not can_confirm(user, po):
        return False
    cur = current_confirmation(po)
    return cur is None or cur.status != PoConfirmation.Status.REJECTED


@transaction.atomic
def reject(request, po, reason):
    from accounts.utils import client_ip

    PoConfirmation.objects.filter(po=po, is_current=True).update(is_current=False)
    c = PoConfirmation.objects.create(
        po=po, status=PoConfirmation.Status.REJECTED, confirmed_by=request.user,
        confirmed_ip=client_ip(request), snapshot=full_snapshot(po), reject_reason=reason,
    )
    log_activity(request, "po_reject", f"PO {po.doc_num}", doc_entry=po.doc_entry, reason=reason)
    from notify.alerts import po_rejected

    po_rejected(po, reason, request.user)
    return c


def can_cancel(user, po):
    if user.role != Role.PURCHASER:
        return False
    cur = current_confirmation(po)
    return cur is not None and cur.status not in (PoConfirmation.Status.CANCELED, PoConfirmation.Status.REJECTED)


@transaction.atomic
def confirm(request, po):
    from accounts.utils import client_ip

    PoConfirmation.objects.filter(po=po, is_current=True).update(is_current=False)
    c = PoConfirmation.objects.create(
        po=po,
        confirmed_by=request.user,
        confirmed_ip=client_ip(request),
        snapshot=full_snapshot(po),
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
        po_id__in=list(by_entry), is_current=True,
        status__in=[PoConfirmation.Status.CONFIRMED, PoConfirmation.Status.REJECTED],
    ):
        po = by_entry[c.po_id]
        if po.status == PurchaseOrder.Status.OPEN and snapshots_differ(c.snapshot, full_snapshot(po)):
            if c.status == PoConfirmation.Status.REJECTED:
                # 거부한 발주를 구매 쪽에서 고치면 외주업체가 다시 수락/거부하도록 신규로 돌림
                c.is_current = False
                c.changed_at = timezone.now()
                c.save(update_fields=["is_current", "changed_at"])
                log_activity(None, "po_changed_after_reject", f"PO {po.doc_num}", doc_entry=po.doc_entry)
                n += 1
                continue
            diff = snapshot_diff(c.snapshot, full_snapshot(po))
            c.status = PoConfirmation.Status.NEEDS_RECONFIRM
            c.changed_at = timezone.now()
            c.save(update_fields=["status", "changed_at"])
            log_activity(None, "po_changed_after_confirm", f"PO {po.doc_num}", doc_entry=po.doc_entry)
            from notify.alerts import po_changed

            po_changed(po, diff)
            n += 1
    return n


def snapshot_diff(old, new):
    """확인 당시와 지금의 차이를 사람이 읽을 문장으로."""
    out = []
    if "drawings" in old:
        old_d, new_d = old.get("drawings", {}), new.get("drawings", {})
        for item in sorted(set(old_d) | set(new_d)):
            a, b = old_d.get(item), new_d.get(item)
            if a != b:
                if b is None:
                    out.append(f"{item} 도면 Rev.{a[1]} 사용 중지")
                elif a is None:
                    out.append(f"{item} 도면 Rev.{b[1]} 새로 등록")
                else:
                    out.append(f"{item} 도면 Rev.{a[1]} → Rev.{b[1]}")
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


# ── 도면 ──────────────────────────────────────────────────────


def current_drawings(item_codes):
    """품목별 현재(가장 최근에 올린, 사용 중인) 도면."""
    out = {}
    for d in Drawing.objects.filter(item_code__in=set(item_codes), is_active=True).order_by("item_code", "-uploaded_at"):
        out.setdefault(d.item_code, d)
    return out


def full_snapshot(po):
    """발주 확인 때 남기는 내용: SAP 발주 + 품목별 현재 도면."""
    snap = po.snapshot()
    codes = [ln[1] for ln in snap["lines"]]
    snap["drawings"] = {code: [d.pk, d.revision] for code, d in current_drawings(codes).items()}
    return snap


def snapshots_differ(old, new):
    if "drawings" not in old:  # 도면 기능 전에 확인한 기록은 SAP 내용만 비교
        new = {k: v for k, v in new.items() if k != "drawings"}
    return old != new


def can_view_item_drawings(user, item_code):
    if user.role == Role.PURCHASER:
        return True
    if user.role == Role.VENDOR:
        return PurchaseOrderLine.objects.filter(item_code=item_code, po__partner_id__in=user.partner_codes).exists()
    return False


def open_orders_with_item(item_code):
    return list(PurchaseOrder.objects.filter(status=PurchaseOrder.Status.OPEN, lines__item_code=item_code).distinct())


@transaction.atomic
def add_drawing(request, po, item_code, revision, upload, note=""):
    d = Drawing.objects.create(
        item_code=item_code,
        revision=revision,
        file=upload,
        original_name=upload.name[:255],
        size=upload.size,
        note=note,
        uploaded_by=request.user,
        source_po=po.doc_entry,
    )
    log_activity(request, "drawing_upload", f"{item_code} Rev.{revision}", drawing=d.pk, doc_entry=po.doc_entry,
                 file=d.original_name)
    flagged = flag_changed_orders(open_orders_with_item(item_code))
    return d, flagged


@transaction.atomic
def deactivate_drawing(request, drawing):
    drawing.is_active = False
    drawing.deactivated_by = request.user
    drawing.deactivated_at = timezone.now()
    drawing.save()
    log_activity(request, "drawing_deactivate", f"{drawing.item_code} Rev.{drawing.revision}", drawing=drawing.pk)
    return flag_changed_orders(open_orders_with_item(drawing.item_code))
