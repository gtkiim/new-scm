import logging

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.db.models import Q
from django.utils import timezone

from accounts.models import Role, User

from .models import Outbox

log = logging.getLogger(__name__)


def vendor_emails(partner_code):
    """그 거래처에 연결된, 사용 중인 외주업체 계정의 이메일 (중복 제거)."""
    qs = (
        User.objects.filter(role=Role.VENDOR, is_active=True, partners__card_code=partner_code)
        .exclude(email="")
        .values_list("email", flat=True)
    )
    return sorted({e.strip().lower() for e in qs if e and e.strip()})


def _fmt_qty(v):
    s = f"{v:,.4f}".rstrip("0").rstrip(".")
    return s


def po_new_message(po):
    lines = list(po.lines.order_by("line_num"))
    url = f"{settings.SITE_URL.rstrip('/')}/orders/po/{po.doc_entry}/"
    rows = "\n".join(
        f"  - {ln.item_code} {ln.description}  {_fmt_qty(ln.quantity)} {ln.unit}  납기 {ln.ship_date or po.doc_due_date:%Y-%m-%d}"
        for ln in lines[:30]
    )
    more = f"\n  외 {len(lines) - 30}개 품목" if len(lines) > 30 else ""
    subject = f"[{settings.MAIL_COMPANY_NAME}] 새 발주 {po.doc_num} ({po.doc_due_date:%m/%d} 납기)"
    body = (
        f"{po.partner.card_name} 담당자님, 안녕하세요.\n\n"
        f"{settings.MAIL_COMPANY_NAME}에서 새 발주가 등록되었습니다.\n\n"
        f"발주번호: {po.doc_num}\n"
        f"발주일: {po.doc_date:%Y-%m-%d}\n"
        f"납기일: {po.doc_due_date:%Y-%m-%d}\n"
        f"구매 담당: {po.buyer_name or '-'}\n"
        f"품목 {len(lines)}개:\n{rows}{more}\n\n"
        f"아래 주소에서 발주 내용을 보고 '수락' 또는 '거부'를 눌러 주세요.\n{url}\n\n"
        f"이 메일은 보내기 전용입니다. 문의는 구매 담당자에게 해 주세요.\n"
    )
    return subject, body


def queue_new_po(po):
    """새 발주 알림을 대기열에 넣음. 넣은 메일 수를 돌려줌."""
    if not settings.MAIL_NOTIFY_NEW_PO:
        return 0
    n = 0
    subject = body = None
    for to in vendor_emails(po.partner_id):
        if subject is None:
            subject, body = po_new_message(po)
        _, created = Outbox.objects.get_or_create(
            kind="po_new", ref=str(po.doc_entry), to=to, defaults={"subject": subject, "body": body}
        )
        n += int(created)
    return n


def pending_deliveries_for(po):
    """이 발주 줄이 들어간, 아직 입고 전인 납품서 번호들."""
    from deliveries.models import Delivery

    return list(
        Delivery.objects.filter(status=Delivery.Status.SUBMITTED, lines__po_doc_entry=po.doc_entry)
        .distinct().order_by("number").values_list("number", flat=True)
    )


def po_cancel_message(po):
    url = f"{settings.SITE_URL.rstrip('/')}/orders/po/{po.doc_entry}/"
    dns = pending_deliveries_for(po)
    dn_text = (
        f"\n이 발주로 만든 납품 예정 납품서가 있습니다: {', '.join(dns)}\n"
        f"아직 보내지 않았다면 출하하지 마시고, 구매 담당자와 처리 방법을 확인해 주세요.\n"
        if dns else ""
    )
    subject = f"[{settings.MAIL_COMPANY_NAME}] 발주 취소 {po.doc_num}"
    body = (
        f"{po.partner.card_name} 담당자님, 안녕하세요.\n\n"
        f"{settings.MAIL_COMPANY_NAME}에서 아래 발주를 취소했습니다.\n\n"
        f"발주번호: {po.doc_num}\n"
        f"발주일: {po.doc_date:%Y-%m-%d}\n"
        f"구매 담당: {po.buyer_name or '-'}\n"
        f"{dn_text}\n"
        f"이 발주는 더 이상 납품서를 만들 수 없습니다.\n{url}\n\n"
        f"이 메일은 보내기 전용입니다. 문의는 구매 담당자에게 해 주세요.\n"
    )
    return subject, body


def queue_canceled_po(po):
    """발주 취소 알림을 대기열에 넣음. 새 발주 알림을 켜 두었을 때만 보냄."""
    if not settings.MAIL_NOTIFY_NEW_PO:
        return 0
    n = 0
    subject = body = None
    for to in vendor_emails(po.partner_id):
        if subject is None:
            subject, body = po_cancel_message(po)
        _, created = Outbox.objects.get_or_create(
            kind="po_cancel", ref=str(po.doc_entry), to=to, defaults={"subject": subject, "body": body}
        )
        n += int(created)
    return n


def send_pending(limit=200):
    """대기 중인 메일을 보냄. (보낸 수, 실패 수)"""
    pending = list(
        Outbox.objects.filter(sent_at__isnull=True, attempts__lt=settings.MAIL_MAX_ATTEMPTS).order_by("created_at")[:limit]
    )
    if not pending:
        return 0, 0
    sent = failed = 0
    try:
        conn = get_connection()
        conn.open()
    except Exception as exc:
        log.warning("메일 서버 연결 실패: %s", exc)
        Outbox.objects.filter(pk__in=[m.pk for m in pending]).update(last_error=f"연결 실패: {exc}"[:500])
        for m in pending:
            Outbox.objects.filter(pk=m.pk).update(attempts=m.attempts + 1)
        return 0, len(pending)
    try:
        for m in pending:
            try:
                EmailMessage(m.subject, m.body, settings.DEFAULT_FROM_EMAIL, [m.to], connection=conn).send()
                m.sent_at, m.last_error = timezone.now(), ""
                sent += 1
            except Exception as exc:
                m.last_error = str(exc)[:500]
                failed += 1
            m.attempts += 1
            m.save(update_fields=["sent_at", "last_error", "attempts"])
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return sent, failed


def failed_q():
    return Q(sent_at__isnull=True, attempts__gte=settings.MAIL_MAX_ATTEMPTS)


_last_keepalive = None


def keepalive(now=None):
    """하루 한 번 메일 서버에 로그인만 했다가 끊음.

    메일플러그 앱 비밀번호는 2주 동안 로그인에 쓰지 않으면 자동으로 지워지므로,
    새 발주가 한동안 없어도 비밀번호가 살아 있게 함. 돌려주는 값: 로그인 시도 여부.
    """
    global _last_keepalive
    if not settings.EMAIL_HOST:
        return False
    now = now or timezone.now()
    if _last_keepalive and now - _last_keepalive < timezone.timedelta(hours=24):
        return False
    _last_keepalive = now
    conn = get_connection()
    try:
        conn.open()
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return True
