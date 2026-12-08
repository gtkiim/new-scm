from django.core.management.base import BaseCommand

from sap.sources import get_source


class Command(BaseCommand):
    help = "HANA 접속과 테이블 조회 권한 확인 (읽기만 함)"

    def handle(self, **opts):
        with get_source("hana") as src:
            for table, result in src.ping().items():
                self.stdout.write(f"{table}: {result}")
