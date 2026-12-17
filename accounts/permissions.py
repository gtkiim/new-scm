from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(request, *args, **kwargs):
            if request.user.role not in roles:
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


# 외주업체가 열 수 있는 화면: 첫 화면, 발주관리(orders), 납품관리(deliveries), 품질관리(quality의 NCR),
# 견적문의(quotes), 휴대폰 화면(m), 로그인·비밀번호 변경(accounts).
# 단가 계약(contracts), 구매분석, 업체 평가, MRP, 조립가능 등은 메뉴에 없고 주소로 열어도 막는다.
VENDOR_ALLOWED_NAMESPACES = {"dashboard", "orders", "deliveries", "quality", "quotes", "m", "accounts"}


def vendor_may_open(match):
    """외주업체가 이 주소(resolver match)를 열어도 되는지. 이름공간이 없는 주소(도움말, healthz)는 허용."""
    ns = match.namespaces[0] if match.namespaces else ""
    return ns == "" or ns in VENDOR_ALLOWED_NAMESPACES


# 생산관리자는 조회만 한다. 화면을 여는 GET은 각 화면의 role_required에 Role.PRODUCTION을 넣어 허용하고,
# 저장·처리 버튼(POST)은 로그아웃·비밀번호 변경 말고는 모두 막는다 (ReadOnlyRoleMiddleware).
READ_ONLY_ALLOWED_POST = {"accounts:login", "accounts:logout", "accounts:password_change"}


def read_only_may_post(match):
    if match is None:
        return False
    return match.view_name in READ_ONLY_ALLOWED_POST
