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
