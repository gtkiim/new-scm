"""생산실적 읽기. MES_SOURCE:
- sap: ERP 생산입고 (생산오더 기준 입고). MES 실적이 ERP에 생산입고로 들어오는 경우
- mssql: MES DB(MS-SQL) 직접 읽기 (MES_* 설정)
- mock: 테스트 데이터
- none: 끔
어느 쪽이든 읽기만 한다."""

from django.conf import settings

LABELS = {"mssql": "MES", "sap": "ERP 생산입고", "mock": "테스트 데이터"}


class MesNotConfigured(RuntimeError):
    pass


def get_source(name=None):
    name = name or settings.MES_SOURCE
    if name == "mock":
        from .mock import MockMes

        return MockMes()
    if name == "mssql":
        from .mssql import MssqlMes

        return MssqlMes()
    if name == "sap":
        from .sap import SapReceipts

        return SapReceipts()
    if name in ("", "none"):
        raise MesNotConfigured("생산실적 연결(MES_SOURCE)이 꺼져 있습니다.")
    raise ValueError(f"알 수 없는 MES_SOURCE: {name}")
