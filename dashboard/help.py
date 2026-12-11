"""사용 설명서 (/help/). 기능을 바꾸면 templates/help/ 의 설명서와 static/help/img/ 화면도 함께 고친다."""

from django.contrib.auth.views import redirect_to_login
from django.http import Http404
from django.shortcuts import redirect, render

UPDATED = "2026-12-11"

# key: (탭 이름, 본문 템플릿, 로그인 없이 볼 수 있는지)
GUIDES = {
    "vendor": ("외주업체용", "help/vendor.html", True),
    "buyer": ("구매담당용", "help/buyer.html", False),
    "admin": ("시스템관리자용", "help/admin.html", False),
}


def _visible(user):
    if not user.is_authenticated:
        return ["vendor"]
    if user.is_scm_admin:
        return ["vendor", "buyer", "admin"]
    if user.is_purchaser:
        return ["buyer", "vendor"]
    return ["vendor"]


def help_index(request):
    return redirect("help_page", _visible(request.user)[0])


def help_page(request, guide):
    if guide not in GUIDES:
        raise Http404
    if guide not in _visible(request.user):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        raise Http404
    label, body, _ = GUIDES[guide]
    return render(request, "help/page.html", {
        "guide": guide, "body": body, "updated": UPDATED,
        "guides": [(k, GUIDES[k][0]) for k in _visible(request.user)],
    })
