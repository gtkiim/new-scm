"""승인·발주·납기 지연 알림.

바로 보내는 알림 (일이 생긴 순간 대기열에 쌓음)
- 외주업체: 확인한 발주가 ERP에서 바뀜(재확인 필요), 구매담당이 발주 긴급도(긴급/우선/보통)를 바꿈,
  시정조치(NCR) 발행·독촉·보완 요청·반품·처리 방식 변경·종결
- 구매담당: 외주업체가 발주를 거부함, 견적 회신이 들어옴, NCR 회신이 들어옴
- 승인권자: 구매 초안 승인 요청 / 요청한 사람: 승인·반려 결과

매일 한 번 보내는 알림 (ALERT_DAILY_HOUR시 이후 첫 동기화 때)
- 외주업체: 납기 ALERT_DUE_SOON_DAYS일 전 품목, 납기가 지난 미납 품목
- 구매담당: 납기 지연 요약, ALERT_UNCONFIRMED_DAYS일 넘게 확인하지 않은 발주, 만료가 다가오는 단가 계약

메일은 이메일이 있는 사용자에게 항상, 카카오 알림톡은 '알림톡 받기'를 켠 사용자에게 (notify.kakao).
같은 알림(종류, 대상, 받는 곳)은 한 번만 쌓이므로 여러 번 불러도 겹쳐 보내지 않습니다.
"""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from . import services as ns

FOOTER = "\n이 메일은 보내기 전용입니다. 문의는 구매 담당자에게 해 주세요.\n"


def _url(path):
    return f"{settings.SITE_URL.rstrip('/')}{path}"


def _co():
    return settings.MAIL_COMPANY_NAME


# ── 바로 보내는 알림 ──

def po_changed(po, diff=()):
    """확인(수락)한 발주가 ERP에서 바뀌어 '재확인 필요'가 됨 → 외주업체."""
    subject = f"[{_co()}] 발주 {po.doc_num} 변경, 다시 확인해 주세요"
    changes = "".join(f"- {d}\n" for d in diff[:10])
    body = (
        f"{po.partner.card_name} 담당자님, 안녕하세요.\n\n"
        f"이미 수락하신 발주 {po.doc_num}의 내용이 바뀌었습니다.\n"
        f"{changes}\n바뀐 내용을 보시고 다시 '수락' 또는 '거부'를 눌러 주세요.\n{_url(f'/orders/po/{po.doc_entry}/')}\n{FOOTER}"
    )
    stamp = timezone.now().strftime("%Y%m%d%H%M")
    return ns.queue_to_users("po_changed", f"{po.doc_entry}-{stamp}", ns.vendor_users(po.partner_id), subject, body,
                             kakao_text=f"발주 {po.doc_num} 내용이 바뀌었습니다. SCM에서 다시 확인해 주세요.")


URGENCY_KIND = "po_urgency"


def _last_sent_urgency_key(po):
    """업체에 마지막으로 보낸 긴급도 키. 보낸 적이 없으면 처음 값인 보통."""
    from .models import Outbox

    last = (Outbox.objects.filter(kind=URGENCY_KIND, ref__startswith=f"{po.doc_entry}-", sent_at__isnull=False)
            .order_by("-sent_at").values_list("ref", flat=True).first())
    return last.split("-")[1] if last else "normal"


def po_urgency_changed(po, level):
    """구매담당이 발주 긴급도를 바꿈 → 외주업체.

    메일은 다음 동기화(약 5분) 때 나갑니다. 그 사이에 또 바꾸면 아직 안 보낸 알림은 지우고 마지막 값만 보내고,
    업체가 마지막으로 받은 값으로 되돌렸으면 아무것도 보내지 않습니다. 미결 발주만 알립니다."""
    from orders import urgency
    from sap.models import PurchaseOrder

    from .models import Outbox

    Outbox.objects.filter(kind=URGENCY_KIND, ref__startswith=f"{po.doc_entry}-", sent_at__isnull=True).delete()
    key, label = urgency.key(level), urgency.label(level)
    if po.status != PurchaseOrder.Status.OPEN or key == _last_sent_urgency_key(po):
        return 0
    if key == "normal":
        subject = f"[{_co()}] 발주 {po.doc_num} 긴급도: 보통으로 바뀜"
        what = "긴급도가 '보통'으로 바뀌었습니다. 납기일 순서대로 챙겨 주시면 됩니다."
    else:
        subject = f"[{_co()}] 발주 {po.doc_num} '{label}' 발주로 지정 (납기 {po.doc_due_date:%m/%d})"
        what = (f"구매 담당자가 이 발주를 '{label}' 발주로 표시했습니다. "
                + ("다른 발주보다 먼저 챙겨 주세요." if key == "urgent" else "보통 발주보다 먼저 챙겨 주세요."))
    body = (
        f"{po.partner.card_name} 담당자님, 안녕하세요.\n\n"
        f"발주 {po.doc_num} (납기 {po.doc_due_date:%Y-%m-%d})\n{what}\n\n"
        f"발주 보기: {_url(f'/orders/po/{po.doc_entry}/')}\n{FOOTER}"
    )
    stamp = timezone.now().strftime("%Y%m%d%H%M%S")
    return ns.queue_to_users(URGENCY_KIND, f"{po.doc_entry}-{key}-{stamp}", ns.vendor_users(po.partner_id), subject, body,
                             kakao_text=f"발주 {po.doc_num} 긴급도: {label}. SCM에서 확인해 주세요.")


def po_rejected(po, reason, by):
    """외주업체가 발주를 거부함 → 구매담당."""
    subject = f"[{_co()}] {po.partner.card_name} 발주 {po.doc_num} 거부"
    body = (
        f"{po.partner.card_name}에서 발주 {po.doc_num}(납기 {po.doc_due_date:%Y-%m-%d})을 거부했습니다.\n\n"
        f"거부 사유: {reason}\n처리한 사람: {by.get_name()}\n\n{_url(f'/orders/po/{po.doc_entry}/')}\n"
    )
    stamp = timezone.now().strftime("%Y%m%d%H%M")
    return ns.queue_to_users("po_rejected", f"{po.doc_entry}-{stamp}", ns.purchaser_users(), subject, body,
                             kakao_text=f"{po.partner.card_name} 발주 {po.doc_num} 거부: {reason[:60]}")


def rfq_replied(rfq, rv):
    """견적 회신이 들어옴 → 견적문의를 등록한 구매담당."""
    what = "견적 불가로 회신" if rv.status == "declined" else f"{rv.amount:,}원으로 회신" if rv.amount is not None else "회신"
    subject = f"[{_co()}] 견적문의 {rfq.number}: {rv.partner.card_name} {what}"
    body = (
        f"견적문의 {rfq.number} '{rfq.title}'에 {rv.partner.card_name}이(가) {what}했습니다.\n\n"
        f"업체별 견적 비교: {_url(f'/quotes/{rfq.pk}/#compare')}\n"
    )
    stamp = rv.replied_at.strftime("%Y%m%d%H%M%S") if rv.replied_at else ""
    return ns.queue_to_users("rfq_replied", f"{rv.pk}-{stamp}", [rfq.created_by], subject, body)


# ── 시정조치(NCR) ──

def _ncr_url(ncr):
    return _url(f"/quality/{ncr.pk}/")


def _ncr_head(ncr):
    po = f"발주 {ncr.po_doc_num} · " if ncr.po_doc_num else ""
    return (f"NCR 번호: {ncr.number}\n품목: {po}{ncr.item_code} {ncr.item_name}\n"
            f"불량 수량: {ncr.defect_qty.normalize():f} {ncr.unit}\n처리 방식: {ncr.get_disposition_display()}\n")


def _stamp():
    return timezone.now().strftime("%Y%m%d%H%M%S")


def ncr_issued(ncr):
    """구매담당이 NCR 발행 → 외주업체."""
    extra = ""
    if ncr.disposition == "replace":
        extra = "불량품은 반품하고 대체품을 요청합니다." + (f" 대체품 납기: {ncr.replace_due:%Y-%m-%d}" if ncr.replace_due else "") + "\n"
    elif ncr.disposition == "credit":
        extra = "불량품은 반품하고 해당 금액은 대금에서 차감합니다.\n"
    subject = f"[{_co()}] 시정조치 요청 {ncr.number} ({ncr.item_name})"
    body = (
        f"{ncr.partner.card_name} 담당자님, 안녕하세요.\n\n납품하신 품목에서 불량이 나와 시정조치를 요청합니다.\n\n"
        f"{_ncr_head(ncr)}\n불량 내용:\n{ncr.description}\n\n{extra}"
        f"{ncr.reply_due:%Y-%m-%d}까지 발생 원인과 재발 방지 대책을 회신해 주세요.\n{_ncr_url(ncr)}\n{FOOTER}"
    )
    return ns.queue_to_users("ncr_issued", str(ncr.pk), ns.vendor_users(ncr.partner_id), subject, body,
                             kakao_text=f"시정조치 요청 {ncr.number} ({ncr.item_name}). {ncr.reply_due:%m/%d}까지 SCM에서 회신해 주세요.")


def ncr_reminded(ncr):
    subject = f"[{_co()}] 시정조치 {ncr.number} 회신 독촉"
    body = (f"{ncr.partner.card_name} 담당자님, 안녕하세요.\n\n시정조치 {ncr.number}({ncr.item_name}) 회신이 아직 없습니다. "
            f"회신 기한은 {ncr.reply_due:%Y-%m-%d}입니다.\n{_ncr_url(ncr)}\n{FOOTER}")
    return ns.queue_to_users("ncr_remind", f"{ncr.pk}-{_stamp()}", ns.vendor_users(ncr.partner_id), subject, body,
                             kakao_text=f"시정조치 {ncr.number} 회신을 기다립니다. SCM에서 회신해 주세요.")


def ncr_rework(ncr):
    subject = f"[{_co()}] 시정조치 {ncr.number} 회신 보완 요청"
    body = (f"{ncr.partner.card_name} 담당자님, 안녕하세요.\n\n시정조치 {ncr.number} 회신에 보완을 요청합니다.\n\n"
            f"보완할 내용: {ncr.rework_note}\n\n회신을 고쳐 다시 보내 주세요.\n{_ncr_url(ncr)}\n{FOOTER}")
    return ns.queue_to_users("ncr_rework", f"{ncr.pk}-{_stamp()}", ns.vendor_users(ncr.partner_id), subject, body,
                             kakao_text=f"시정조치 {ncr.number} 회신 보완 요청: {ncr.rework_note[:60]}")


def ncr_returned(ncr):
    """구매담당이 불량품을 반품 보냄 → 외주업체."""
    if ncr.disposition == "replace":
        what = "대체품을 보내 주세요." + (f" 대체품 납기: {ncr.replace_due:%Y-%m-%d}" if ncr.replace_due else "")
    else:
        what = "반품 금액은 대금에서 차감합니다."
    subject = f"[{_co()}] 불량품 반품 {ncr.number} ({ncr.item_name})"
    body = (f"{ncr.partner.card_name} 담당자님, 안녕하세요.\n\n시정조치 {ncr.number}의 불량품을 "
            f"{ncr.returned_at:%Y-%m-%d}에 반품했습니다.\n\n{_ncr_head(ncr)}반품 수량: {ncr.return_qty_value.normalize():f} {ncr.unit}\n\n"
            f"{what}\n{_ncr_url(ncr)}\n{FOOTER}")
    return ns.queue_to_users("ncr_returned", f"{ncr.pk}", ns.vendor_users(ncr.partner_id), subject, body,
                             kakao_text=f"불량품 반품 {ncr.number} ({ncr.item_name}). {what}")


def ncr_disposition_changed(ncr):
    subject = f"[{_co()}] 시정조치 {ncr.number} 처리 방식 변경: {ncr.get_disposition_display()}"
    body = (f"{ncr.partner.card_name} 담당자님, 안녕하세요.\n\n시정조치 {ncr.number}의 불량품 처리 방식이 "
            f"'{ncr.get_disposition_display()}'(으)로 바뀌었습니다.\n{_ncr_url(ncr)}\n{FOOTER}")
    return ns.queue_to_users("ncr_disposition", f"{ncr.pk}-{_stamp()}", ns.vendor_users(ncr.partner_id), subject, body)


def ncr_closed(ncr):
    subject = f"[{_co()}] 시정조치 {ncr.number} 종결"
    body = (f"{ncr.partner.card_name} 담당자님, 안녕하세요.\n\n시정조치 {ncr.number}({ncr.item_name})을(를) 종결했습니다."
            f"{' ' + ncr.close_note if ncr.close_note else ''}\n{_ncr_url(ncr)}\n{FOOTER}")
    return ns.queue_to_users("ncr_closed", str(ncr.pk), ns.vendor_users(ncr.partner_id), subject, body)


def ncr_replied(ncr):
    """외주업체 회신 → NCR을 발행한 구매담당."""
    subject = f"[{_co()}] 시정조치 {ncr.number}: {ncr.partner.card_name} 회신"
    body = (f"{ncr.partner.card_name}이(가) 시정조치 {ncr.number}({ncr.item_name})에 회신했습니다.\n\n"
            f"발생 원인: {ncr.cause}\n재발 방지 대책: {ncr.countermeasure}\n적용일: {ncr.apply_date:%Y-%m-%d}\n"
            + (f"대체품 납품 가능일: {ncr.replace_promise:%Y-%m-%d}\n" if ncr.replace_promise else "")
            + f"\n{_ncr_url(ncr)}\n")
    return ns.queue_to_users("ncr_replied", f"{ncr.pk}-{_stamp()}", [ncr.created_by], subject, body)


def approval_requested(plan):
    """구매 초안 승인 요청 → 승인권자."""
    subject = f"[{_co()}] 승인 요청: {plan.number} {plan.title}"
    body = (
        f"{plan.requested_by.get_name()}님이 {plan.get_kind_display()} {plan.number} '{plan.title}' 승인을 요청했습니다.\n\n"
        f"발주할 품목 {plan.lines.filter(order_qty__gt=0).count()}개\n"
        f"{plan.request_note + chr(10) if plan.request_note else ''}\n{_url(plan.get_absolute_url())}\n"
    )
    users = [u for u in ns.approver_users() if u.pk != plan.requested_by_id] or ns.approver_users()
    stamp = plan.requested_at.strftime("%Y%m%d%H%M%S")
    return ns.queue_to_users("approval_req", f"{plan.pk}-{stamp}", users, subject, body,
                             kakao_text=f"{plan.number} {plan.title} 승인 요청이 왔습니다.")


def approval_decided(plan, approved):
    """승인 또는 반려 → 승인을 요청한 사람."""
    word = "승인" if approved else "반려"
    subject = f"[{_co()}] {plan.number} {word}: {plan.title}"
    body = (
        f"{plan.decided_by.get_name()}님이 {plan.get_kind_display()} {plan.number} '{plan.title}'을(를) {word}했습니다.\n"
        f"{('메모: ' + plan.decision_note + chr(10)) if plan.decision_note else ''}\n{_url(plan.get_absolute_url())}\n"
    )
    stamp = plan.decided_at.strftime("%Y%m%d%H%M%S")
    users = [plan.requested_by] if plan.requested_by else []
    return ns.queue_to_users("approval_done", f"{plan.pk}-{stamp}", users, subject, body,
                             kakao_text=f"{plan.number} {plan.title}: {word}")


# ── 매일 알림 ──

def _open_lines():
    from sap.models import PurchaseOrder, PurchaseOrderLine

    return (PurchaseOrderLine.objects.filter(po__status=PurchaseOrder.Status.OPEN, line_open=True, open_qty__gt=0)
            .select_related("po", "po__partner"))


def _due(ln):
    return ln.ship_date or ln.po.doc_due_date


def _line_text(ln, today):
    d = _due(ln)
    late = (today - d).days
    tail = f" ({late}일 지남)" if late > 0 else ""
    return f"- 발주 {ln.po.doc_num} · {ln.item_code} {ln.description[:30]} · 미납 {ln.open_qty.normalize():,f} {ln.unit} · 납기 {d:%m/%d}{tail}"


def lines_due_between(start, end):
    return [ln for ln in _open_lines() if start <= _due(ln) <= end]


def overdue_lines(today):
    return [ln for ln in _open_lines() if _due(ln) < today]


def unconfirmed_orders(today):
    """발주일로부터 ALERT_UNCONFIRMED_DAYS일이 지나도록 외주업체가 수락·거부하지 않은 미결 발주."""
    from orders.services import confirm_state_filter
    from sap.models import PurchaseOrder

    limit = today - timedelta(days=settings.ALERT_UNCONFIRMED_DAYS)
    qs = PurchaseOrder.objects.filter(doc_date__lte=limit).select_related("partner")
    return list(confirm_state_filter(qs, "todo").order_by("doc_date", "doc_num"))


def daily(today=None):
    """매일 알림을 쌓음. {종류: 쌓은 수}"""
    today = today or timezone.localdate()
    key = f"{today:%Y%m%d}"
    out = {"납기 임박": 0, "납기 지남": 0, "구매 요약": 0, "단가 계약 만료": 0}

    # 외주업체: 납기 임박 / 납기 지남 (업체별로 묶어 한 통)
    soon = lines_due_between(today, today + timedelta(days=settings.ALERT_DUE_SOON_DAYS))
    late = overdue_lines(today)
    by_vendor = {}
    for ln in soon:
        by_vendor.setdefault(ln.po.partner, ([], []))[0].append(ln)
    for ln in late:
        by_vendor.setdefault(ln.po.partner, ([], []))[1].append(ln)
    for partner, (s_lines, l_lines) in (by_vendor.items() if settings.ALERT_VENDOR_DAILY else []):
        users = ns.vendor_users(partner.card_code)
        if not users:
            continue
        if s_lines:
            subject = f"[{_co()}] 납기 {settings.ALERT_DUE_SOON_DAYS}일 안 품목 {len(s_lines)}건"
            body = (f"{partner.card_name} 담당자님, 안녕하세요.\n\n납기가 {settings.ALERT_DUE_SOON_DAYS}일 안으로 다가온 "
                    f"미납 품목입니다. 출하 준비와 납품서 작성을 부탁드립니다.\n\n"
                    + "\n".join(_line_text(ln, today) for ln in sorted(s_lines, key=_due)[:30])
                    + f"\n\n{_url('/orders/po/?state=open')}\n{FOOTER}")
            out["납기 임박"] += ns.queue_to_users("due_soon", f"{partner.card_code}-{key}", users, subject, body,
                                                 kakao_text=f"납기가 다가온 미납 품목 {len(s_lines)}건이 있습니다.")
        if l_lines:
            subject = f"[{_co()}] 납기 지난 미납 품목 {len(l_lines)}건"
            body = (f"{partner.card_name} 담당자님, 안녕하세요.\n\n납기가 지났는데 아직 입고되지 않은 품목입니다. "
                    f"납품 예정일을 구매 담당자에게 알려 주세요.\n\n"
                    + "\n".join(_line_text(ln, today) for ln in sorted(l_lines, key=_due)[:30])
                    + f"\n\n{_url('/orders/po/')}\n{FOOTER}")
            out["납기 지남"] += ns.queue_to_users("overdue", f"{partner.card_code}-{key}", users, subject, body,
                                                 kakao_text=f"납기가 지난 미납 품목 {len(l_lines)}건이 있습니다.")

    # 구매담당: 납기 지연과 미확인 발주 요약 한 통 (오늘 자동 발주 제안이 있으면 함께)
    unconf = unconfirmed_orders(today)
    buyers = ns.purchaser_users()
    from mrp.models import MrpPlan

    auto = (MrpPlan.objects.filter(kind=MrpPlan.Kind.AUTO, created_at__date=today, status=MrpPlan.Status.DRAFT)
            .order_by("-created_at").first())
    auto_n = auto.lines.filter(order_qty__gt=0).count() if auto else 0
    if buyers and (late or unconf or auto_n):
        parts = []
        if auto_n:
            parts.append(f"■ 오늘 자동 발주 제안: {auto_n}개 품목 ({auto.number})\n{_url(auto.get_absolute_url())}\n")
        if late:
            vend = {}
            for ln in late:
                vend.setdefault(ln.po.partner.card_name, []).append(ln)
            parts.append(f"■ 납기 지난 미납 {len(late)}건 ({len(vend)}개 업체)")
            for name, lines in sorted(vend.items(), key=lambda kv: -len(kv[1]))[:15]:
                worst = max((today - _due(ln)).days for ln in lines)
                parts.append(f"- {name}: {len(lines)}건, 가장 늦은 것 {worst}일 지남")
        if unconf:
            parts.append(f"\n■ {settings.ALERT_UNCONFIRMED_DAYS}일 넘게 업체가 확인하지 않은 발주 {len(unconf)}건")
            for po in unconf[:20]:
                parts.append(f"- 발주 {po.doc_num} · {po.partner.card_name} · 발주일 {po.doc_date:%m/%d} · 납기 {po.doc_due_date:%m/%d}")
        subject = f"[{_co()}] 오늘의 구매 알림: 납기 지연 {len(late)}건, 미확인 발주 {len(unconf)}건, 발주 제안 {auto_n}품목"
        body = "\n".join(parts) + f"\n\n{_url('/')}\n"
        out["구매 요약"] += ns.queue_to_users("buyer_daily", key, buyers, subject, body,
                                            kakao_text=f"납기 지연 {len(late)}건, 미확인 발주 {len(unconf)}건이 있습니다.")

    # 구매담당: 만료가 다가오는 단가 계약
    from contracts.services import expiring

    exp = expiring(today, settings.ALERT_CONTRACT_DAYS)
    if buyers and exp:
        subject = f"[{_co()}] {settings.ALERT_CONTRACT_DAYS}일 안에 끝나는 단가 계약 {len(exp)}건"
        body = "\n".join(
            f"- {c.partner.card_name} · {c.item_code} {c.item_name[:30]} · {c.price.normalize():,f}원 · {c.valid_to:%Y-%m-%d}까지"
            for c in exp[:40]
        ) + f"\n\n{_url('/contracts/?f=expiring')}\n"
        # 같은 계약 묶음이면 일주일에 한 번만: 주 단위 키
        week = f"{today:%G%V}"
        out["단가 계약 만료"] += ns.queue_to_users("contract_exp", week, buyers, subject, body)
    return out


DAILY_KEY = "daily_alerts"


def maybe_run_daily(now=None):
    """하루 한 번만 daily()를 돌림. 돌렸으면 결과, 아니면 None."""
    from sap.models import SyncWatermark

    now = timezone.localtime(now or timezone.now())
    if now.hour < settings.ALERT_DAILY_HOUR:
        return None
    today = now.date()
    mark = SyncWatermark.objects.filter(entity=DAILY_KEY).first()
    if mark and timezone.localtime(mark.value).date() >= today:
        return None
    # 다음 날 다시 돌지 않도록 먼저 표시 (알림 중 오류가 나도 같은 날 여러 번 보내지 않게)
    SyncWatermark.objects.update_or_create(entity=DAILY_KEY, defaults={"value": now})
    result = {}
    if settings.AUTO_SUGGEST_DAILY:
        from mrp.services import create_daily_auto

        try:
            plan = create_daily_auto(today)
            if plan is not None:
                result["자동 발주 제안 품목"] = plan.lines.filter(order_qty__gt=0).count()
        except Exception as exc:  # 자동 제안 실패가 알림을 막으면 안 됨
            result["자동 발주 제안 오류"] = str(exc)[:100]
    result.update(daily(today))
    return result
