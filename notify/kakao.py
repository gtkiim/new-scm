"""카카오 알림톡 보내기.

알림톡은 발송 대행사(예: NHN Cloud, 솔라피, 알리고) 계약과 카카오 비즈니스 채널, 문구(템플릿) 사전 심사가 있어야 보낼 수 있습니다.
계약 전에는 .env의 KAKAO_PROVIDER를 비워 두면 알림톡을 쌓지 않고 메일만 보냅니다.

- KAKAO_PROVIDER=log : 실제로 보내지 않고 서버 로그에만 남김 (시험용)
- 대행사를 정하면 아래 PROVIDERS에 그 대행사 함수를 하나 더하고 KAKAO_* 키는 .env에만 둡니다.
"""

import logging

from django.conf import settings

log = logging.getLogger(__name__)


def _log(phone, title, text):
    log.info("[알림톡 시험] %s · %s · %s", phone, title, text.replace("\n", " / ")[:200])


PROVIDERS = {"log": _log}


def send(phone, title, text):
    provider = PROVIDERS.get(settings.KAKAO_PROVIDER)
    if provider is None:
        raise RuntimeError(f"알림톡 발송 대행사 설정이 없습니다: KAKAO_PROVIDER={settings.KAKAO_PROVIDER!r}")
    provider(phone, title, text)
