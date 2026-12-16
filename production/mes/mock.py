"""테스트용 MES 생산실적: SAP 테스트 데이터의 완제품(FG-*)을 평일마다 만든 것처럼 날짜·품목으로 정해진 수량을 만든다."""

import random
from datetime import timedelta
from decimal import Decimal

from sap.mock_data import FG

from .base import MesSource

# 품목마다 하루 생산 확률과 수량 범위 (FG-20003은 100개 묶음 단위 품목이라 적게)
PROFILE = {0: (0.8, 800, 2400), 1: (0.6, 500, 1800), 2: (0.4, 5, 30), 3: (0.5, 300, 1200), 4: (0.7, 600, 2000), 5: (0.5, 400, 1500)}


class MockMes(MesSource):
    name = "mock"

    def results(self, date_from, date_to):
        out, day = [], date_from
        while day <= date_to:
            if day.weekday() < 5:
                for j, name in enumerate(FG):
                    rnd = random.Random(f"{day.isoformat()}:{j}")
                    p, lo, hi = PROFILE[j]
                    if rnd.random() < p:
                        out.append({"work_date": day, "item_code": f"FG-{20001 + j}", "item_name": name,
                                    "qty": Decimal(rnd.randrange(lo, hi) // 10 * 10 or lo), "unit": "EA"})
            day += timedelta(days=1)
        return out
