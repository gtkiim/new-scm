"""SAP → 새 SCM 복사본 동기화.

- 처음: 최근 SAP_INITIAL_DAYS(기본 365일) 발주 전체
- 그 뒤: 표마다 마지막으로 본 SAP 수정일 이후 바뀐 문서만 (같은 날짜는 겹쳐 읽고 덮어씀)
- 발주가 바뀌면 확인 기록과 비교해 '재확인 필요'로 바꿈 (orders.services)
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import mapping
from .models import (
    BusinessPartner, GoodsReceipt, GoodsReceiptLine, GoodsReturn, GoodsReturnLine, Item, PurchaseOrder, PurchaseOrderLine, SyncRun, SyncWatermark,
    WorkOrder,
)
from .sources import get_source

log = logging.getLogger(__name__)


def _watermark(entity):
    wm = SyncWatermark.objects.filter(entity=entity).first()
    return wm.value if wm else None


def _bump(entity, values):
    values = [v for v in values if v]
    if not values:
        return
    newest = max(values)
    current = _watermark(entity)
    if current is None or newest > current:
        SyncWatermark.objects.update_or_create(entity=entity, defaults={"value": newest})


def _since(entity, full):
    if full:
        return None
    wm = _watermark(entity)
    return timezone.localtime(wm).date() if wm else None


def _ensure_partner(code, name=""):
    """발주에 나온 거래처가 아직 복사되지 않았으면 자리만 만들어 둠.
    이름은 발주서에 적힌 업체명으로 채우고, 코드만 들어간 자리는 이름을 고쳐 둠."""
    name = (name or "").strip()
    bp, created = BusinessPartner.objects.get_or_create(card_code=code, defaults={"card_name": name or code})
    if not created and name and bp.card_name == bp.card_code:
        bp.card_name = name
        bp.save(update_fields=["card_name"])


def _fill_placeholder_partners(source):
    """이름이 코드뿐인 거래처를 OCRD에서 코드로 직접 읽어 채움.
    새로 등록한 업체가 날짜 조건 등으로 거래처 동기화에서 빠졌을 때를 메움."""
    codes = [c for c, n in BusinessPartner.objects.values_list("card_code", "card_name") if c == n]
    if not codes:
        return 0
    rows = list(source.partners_by_codes(codes))
    for r in rows:
        code, fields = mapping.partner_fields(r)
        BusinessPartner.objects.update_or_create(card_code=code, defaults=fields)
    return len(rows)


def run_sync(source=None, full=False):
    """동기화 1회 실행. SyncRun을 돌려줌. 실패해도 예외를 밖으로 던지지 않음."""
    run = SyncRun.objects.create(started_at=timezone.now(), source=source.name if source else settings.SAP_SOURCE)
    counts = {}
    own_source = source is None
    try:
        if own_source:
            source = get_source()
        initial = _watermark("OPOR") is None
        run.full = full or initial
        today = timezone.localdate()
        initial_from = today - timedelta(days=settings.SAP_INITIAL_DAYS)

        with transaction.atomic():
            # 거래처
            rows = list(source.partners(_since("OCRD", full)))
            for r in rows:
                code, fields = mapping.partner_fields(r)
                BusinessPartner.objects.update_or_create(card_code=code, defaults=fields)
            counts["거래처"] = len(rows)
            _bump("OCRD", [mapping.sap_timestamp(r.get("UpdateDate"), r.get("UpdateTS")) for r in rows])

            # 품목
            rows = list(source.items(_since("OITM", full)))
            for r in rows:
                code, fields = mapping.item_fields(r)
                Item.objects.update_or_create(item_code=code, defaults=fields)
            counts["품목"] = len(rows)
            _bump("OITM", [mapping.sap_timestamp(r.get("UpdateDate"), r.get("UpdateTS")) for r in rows])

            # 발주 머리 + 줄
            headers = list(source.purchase_orders(_since("OPOR", full), initial_from))
            entries = [int(r["DocEntry"]) for r in headers]
            lines_by_doc = {}
            if entries:
                for ln in source.purchase_order_lines(entries):
                    lines_by_doc.setdefault(int(ln["DocEntry"]), []).append(ln)
            changed_pos = []
            new_pos = []
            canceled_pos = []
            prev_status = dict(PurchaseOrder.objects.filter(doc_entry__in=entries).values_list("doc_entry", "status"))
            for r in headers:
                entry, fields = mapping.po_fields(r)
                _ensure_partner(fields["partner_id"], r.get("CardName"))
                # B1에서 구매오더를 취소하면 CANCELED=Y, UpdateDate가 바뀌어 여기로 다시 들어옴
                if (prev_status.get(entry) not in (None, PurchaseOrder.Status.CANCELED)
                        and fields["status"] == PurchaseOrder.Status.CANCELED):
                    canceled_pos.append(entry)
                po, created = PurchaseOrder.objects.update_or_create(doc_entry=entry, defaults=fields)
                if created:
                    new_pos.append(po)
                # 줄은 지우고 새로 만들지 않고 고쳐 씀 (납품서가 발주 줄을 가리키고 있음)
                seen = []
                for ln in lines_by_doc.get(entry, []):
                    f = mapping.po_line_fields(ln)
                    PurchaseOrderLine.objects.update_or_create(po=po, line_num=f.pop("line_num"), defaults=f)
                    seen.append(int(ln["LineNum"]))
                PurchaseOrderLine.objects.filter(po=po).exclude(line_num__in=seen).delete()
                changed_pos.append(po)
            counts["발주"] = len(headers)
            counts["발주 줄"] = sum(len(v) for v in lines_by_doc.values())
            _bump("OPOR", [mapping.sap_timestamp(r.get("UpdateDate"), r.get("UpdateTS")) for r in headers])

            # 작업지시
            rows = list(source.work_orders(_since("OWOR", full), initial_from))
            for r in rows:
                entry, fields = mapping.wo_fields(r)
                if fields["partner_id"]:
                    _ensure_partner(fields["partner_id"])
                WorkOrder.objects.update_or_create(doc_entry=entry, defaults=fields)
            counts["작업지시"] = len(rows)

            # 발주·작업지시에만 먼저 나온 거래처는 OCRD에서 코드로 다시 읽어 채움
            filled = _fill_placeholder_partners(source)
            if filled:
                counts["거래처 보충"] = filled
            _bump("OWOR", [mapping.sap_timestamp(r.get("UpdateDate"), r.get("UpdateTS")) for r in rows])

            # 입고 (OPDN/PDN1) → 납품서 자동 입고 완료
            receipt_from = today - timedelta(days=settings.SAP_RECEIPT_INITIAL_DAYS)
            headers = list(source.goods_receipts(_since("OPDN", full), receipt_from))
            entries = [int(r["DocEntry"]) for r in headers]
            rlines = {}
            if entries:
                for ln in source.goods_receipt_lines(entries):
                    rlines.setdefault(int(ln["DocEntry"]), []).append(ln)
            for r in headers:
                entry, fields = mapping.receipt_fields(r)
                rec, _ = GoodsReceipt.objects.update_or_create(doc_entry=entry, defaults=fields)
                seen = []
                for ln in rlines.get(entry, []):
                    num, f = mapping.receipt_line_fields(ln)
                    GoodsReceiptLine.objects.update_or_create(receipt=rec, line_num=num, defaults=f)
                    seen.append(num)
                GoodsReceiptLine.objects.filter(receipt=rec).exclude(line_num__in=seen).delete()
            counts["입고"] = len(headers)
            _bump("OPDN", [mapping.sap_timestamp(r.get("UpdateDate"), r.get("UpdateTS")) for r in headers])

            # 구매 반품 (ORPD/RPD1) → 업체 평가 불량률
            return_from = today - timedelta(days=settings.SAP_RETURN_INITIAL_DAYS)
            headers = list(source.goods_returns(_since("ORPD", full), return_from))
            entries = [int(r["DocEntry"]) for r in headers]
            rlines = {}
            if entries:
                for ln in source.goods_return_lines(entries):
                    rlines.setdefault(int(ln["DocEntry"]), []).append(ln)
            for r in headers:
                entry, fields = mapping.return_fields(r)
                ret, _ = GoodsReturn.objects.update_or_create(doc_entry=entry, defaults=fields)
                seen = []
                for ln in rlines.get(entry, []):
                    num, f = mapping.return_line_fields(ln)
                    GoodsReturnLine.objects.update_or_create(ret=ret, line_num=num, defaults=f)
                    seen.append(num)
                GoodsReturnLine.objects.filter(ret=ret).exclude(line_num__in=seen).delete()
            if headers:
                counts["반품"] = len(headers)
            _bump("ORPD", [mapping.sap_timestamp(r.get("UpdateDate"), r.get("UpdateTS")) for r in headers])

            from deliveries.services import match_receipts

            counts["자동 입고 완료된 납품서"] = match_receipts()

            # 확인 후 바뀐 발주 → 재확인 필요
            from orders.services import flag_changed_orders

            counts["재확인 필요로 바뀐 발주"] = flag_changed_orders(changed_pos)

            # 새 발주 → 외주업체 메일 대기열 (맨 처음 복사 때는 옛 발주라 보내지 않음)
            if not initial:
                from notify.services import queue_new_po

                counts["새 발주 메일"] = sum(
                    queue_new_po(po) for po in new_pos if po.status == PurchaseOrder.Status.OPEN
                )
            # SAP에서 취소된 발주 → 외주업체에 취소 알림 (납품 예정 납품서가 있으면 함께 알림)
            if canceled_pos:
                counts["취소된 발주"] = len(canceled_pos)
                if not initial:
                    from notify.services import queue_canceled_po

                    counts["발주 취소 메일"] = sum(
                        queue_canceled_po(po) for po in PurchaseOrder.objects.filter(doc_entry__in=canceled_pos)
                    )

        run.success = True
    except Exception as exc:
        log.exception("SAP 동기화 실패")
        run.error = f"{type(exc).__name__}: {exc}"
    finally:
        if own_source and source is not None:
            source.close()
        run.counts = counts
        run.finished_at = timezone.now()
        run.save()
    return run


def last_success():
    return SyncRun.objects.filter(success=True).order_by("-started_at").first()


def consecutive_failures():
    n = 0
    for ok in SyncRun.objects.order_by("-started_at").values_list("success", flat=True)[:20]:
        if ok:
            break
        n += 1
    return n
