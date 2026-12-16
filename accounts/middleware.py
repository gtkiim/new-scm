from django.shortcuts import redirect
from django.urls import reverse


class PasswordChangeRequiredMiddleware:
    """임시 비밀번호이거나 기한이 지난 비밀번호면 변경 화면으로 보냄."""

    allowed_names = {"accounts:password_change", "accounts:logout"}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            if user.must_change_password or user.password_expired():
                allowed = {reverse(n) for n in self.allowed_names}
                if request.path not in allowed and not request.path.startswith(("/static/", "/help/")):
                    return redirect("accounts:password_change")
        return self.get_response(request)


class PostOnlyRedirectMiddleware:
    """버튼(POST) 주소가 GET으로 열리면 오류(405) 대신 바로 위 화면으로 보냄.

    로그인이 끊긴 채 '다시 계산' 같은 버튼을 누르면 로그인 화면이 그 주소를 기억했다가
    로그인 뒤 GET으로 열어 405 오류가 났음. 버튼 작업은 다시 누르도록 안내함.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if (request.method == "GET" and response.status_code == 405
                and getattr(request, "user", None) is not None and request.user.is_authenticated):
            from django.contrib import messages
            from django.http import HttpResponseRedirect
            from django.urls import Resolver404, resolve

            parts = [p for p in request.path.split("/") if p]
            target = "/"
            while parts:
                parts.pop()
                candidate = "/" + "/".join(parts) + ("/" if parts else "")
                try:
                    resolve(candidate)
                except Resolver404:
                    continue
                target = candidate
                break
            messages.warning(request, "로그인이 끊겨 앞의 버튼 작업은 처리되지 않았습니다. 필요하면 다시 눌러 주세요.")
            return HttpResponseRedirect(target)
        return response


class VendorMenuLimitMiddleware:
    """외주업체는 발주관리·납품관리·품질관리 화면만 연다. 다른 주소는 메뉴에 없어도 직접 열 수 없게 403."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated or not user.is_vendor:
            return None
        from django.core.exceptions import PermissionDenied

        from .permissions import vendor_may_open

        if not vendor_may_open(request.resolver_match):
            raise PermissionDenied
        return None
