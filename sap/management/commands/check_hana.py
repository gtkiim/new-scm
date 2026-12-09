from django.core.management.base import BaseCommand

from sap.sources import get_source


class Command(BaseCommand):
    help = "HANA 접속과 테이블 조회 권한 확인 (읽기만 함). --mrp: 구매 MRP가 읽는 품목 값 예시"

    def add_arguments(self, parser):
        parser.add_argument("--mrp", action="store_true", help="BOM 하위품목 10개의 업체·MOQ·배수·리드타임·단가·재고 보기")

    def handle(self, mrp=False, **opts):
        with get_source("hana") as src:
            for table, result in src.ping().items():
                self.stdout.write(f"{table}: {result}")
            if mrp:
                self.stdout.write("\n품목코드 | 업체 | MOQ | 배수 | 리드타임 | 최근단가 | 재고 | 미입고")
                for r in src.planning_sample():
                    self.stdout.write(" | ".join(str(r.get(k)) for k in (
                        "ItemCode", "U_MrpVendor", "U_MrpMoq", "U_MrpMultiple", "U_MrpLead", "U_MrpPrice", "OnHand", "OnOrder")))
