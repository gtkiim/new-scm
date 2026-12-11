from django.conf import settings


def site(request):
    return {"SHOW_PILOT_BANNER": settings.SHOW_PILOT_BANNER, "KAKAO_ON": bool(settings.KAKAO_PROVIDER)}
