from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from sap import mock_data


class Command(BaseCommand):
    help = (
        "SAP 모양 테스트 데이터: generate(새로 만들기) / simulate(SAP 변경 흉내) / "
        "receive 납품서번호(그 납품서대로 SAP 입고한 것처럼) / cancel 발주번호(B1에서 구매오더 취소한 것처럼)"
    )

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["generate", "simulate", "receive", "cancel"])
        parser.add_argument("number", nargs="?", help="receive: 납품서 번호 (예: D2612-0001) / cancel: 발주번호")
        parser.add_argument("--seed", type=int, default=None)
        parser.add_argument("--no-ref", action="store_true", help="receive: 참조번호에 납품서 번호를 적지 않음")

    def handle(self, action, number, seed, no_ref, **opts):
        if settings.SAP_SOURCE != "mock":
            raise CommandError("SAP_SOURCE=mock 일 때만 쓸 수 있습니다.")
        path = settings.SAP_MOCK_DATA_PATH
        if action == "generate":
            data = mock_data.generate(seed=seed if seed is not None else 42)
            mock_data.save(data, path)
            self.stdout.write(self.style.SUCCESS(
                f"{path}에 거래처 {len(data['OCRD'])}, 품목 {len(data['OITM'])}, 발주 {len(data['OPOR'])}, "
                f"발주 줄 {len(data['POR1'])}, 입고 {len(data['OPDN'])}, 작업지시 {len(data['OWOR'])}건을 만들었습니다."))
        elif action == "simulate":
            data = mock_data.load(path)
            for note in mock_data.simulate_changes(data, seed=seed):
                self.stdout.write(f"- {note}")
            mock_data.save(data, path)
        elif action == "cancel":
            data = mock_data.load(path)
            try:
                mock_data.cancel_po(data, int(number))
            except (StopIteration, TypeError, ValueError):
                raise CommandError(f"발주 {number}이(가) 없습니다.")
            mock_data.save(data, path)
            self.stdout.write(self.style.SUCCESS(f"발주 {number}을(를) 취소했습니다. 'python manage.py sync_sap' 후 SCM에 반영됩니다."))
        else:
            from deliveries.models import Delivery

            d = Delivery.objects.filter(number=number).first()
            if d is None:
                raise CommandError(f"납품서 {number}이(가) 없습니다.")
            data = mock_data.load(path)
            picks = [(l.po_doc_entry, l.po_line_num, float(l.quantity)) for l in d.lines.all()]
            num = mock_data.post_receipt(data, d.partner_id, picks, "" if no_ref else d.number)
            mock_data.save(data, path)
            self.stdout.write(self.style.SUCCESS(
                f"SAP 입고 {num}을(를) 만들었습니다. 'python manage.py sync_sap' 후 납품서가 입고 완료로 바뀝니다."))
