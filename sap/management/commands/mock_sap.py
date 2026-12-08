from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from sap import mock_data


class Command(BaseCommand):
    help = "SAP 모양 테스트 데이터: generate(새로 만들기) / simulate(SAP 변경 흉내)"

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["generate", "simulate"])
        parser.add_argument("--seed", type=int, default=None)

    def handle(self, action, seed, **opts):
        if settings.SAP_SOURCE != "mock":
            raise CommandError("SAP_SOURCE=mock 일 때만 쓸 수 있습니다.")
        path = settings.SAP_MOCK_DATA_PATH
        if action == "generate":
            data = mock_data.generate(seed=seed if seed is not None else 42)
            mock_data.save(data, path)
            self.stdout.write(self.style.SUCCESS(
                f"{path}에 거래처 {len(data['OCRD'])}, 품목 {len(data['OITM'])}, 발주 {len(data['OPOR'])}, "
                f"발주 줄 {len(data['POR1'])}, 작업지시 {len(data['OWOR'])}건을 만들었습니다."))
        else:
            data = mock_data.load(path)
            for note in mock_data.simulate_changes(data, seed=seed):
                self.stdout.write(f"- {note}")
            mock_data.save(data, path)
