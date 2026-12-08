from django.conf import settings


def get_source(name=None):
    name = name or settings.SAP_SOURCE
    if name == "mock":
        from .mock import MockSource

        return MockSource(settings.SAP_MOCK_DATA_PATH)
    if name == "hana":
        from .hana import HanaSource

        return HanaSource(settings.HANA)
    raise ValueError(f"알 수 없는 SAP_SOURCE: {name}")
