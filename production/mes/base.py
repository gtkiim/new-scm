from abc import ABC, abstractmethod
from collections.abc import Iterable
from datetime import date


class MesSource(ABC):
    name = "base"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        pass

    @abstractmethod
    def results(self, date_from: date, date_to: date) -> Iterable[dict]:
        """생산실적 (양품 기준). 열: work_date(date), item_code, item_name, qty(Decimal), unit(없으면 '')"""
