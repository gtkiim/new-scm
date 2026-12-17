"""새 SCM 설정.

모든 비밀 정보와 환경별 값은 환경 변수(.env)에서 읽습니다. 코드에 비밀번호를 적지 않습니다.
"""

import os
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    return [v.strip() for v in os.environ.get(name, default).split(",") if v.strip()]


DEBUG = env_bool("DJANGO_DEBUG", False)
SECRET_KEY = env("DJANGO_SECRET_KEY") or ("dev-only-insecure-key" if DEBUG else None)
if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY 환경 변수가 필요합니다.")

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS", "")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "axes",
    "accounts",
    "sap",
    "orders",
    "quotes",
    "deliveries",
    "notify",
    "dashboard",
    "mrp",
    "analysis",
    "contracts",
    "evaluation",
    "quality",
    "production",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "accounts.middleware.PasswordChangeRequiredMiddleware",
    "accounts.middleware.PostOnlyRedirectMiddleware",
    "accounts.middleware.VendorMenuLimitMiddleware",
    "accounts.middleware.ReadOnlyRoleMiddleware",
    # axes는 반드시 마지막
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "sap.context_processors.sync_status",
                "dashboard.menu.context",
                "accounts.context_processors.site",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("POSTGRES_DB", "scm"),
        "USER": env("POSTGRES_USER", "scm"),
        "PASSWORD": env("POSTGRES_PASSWORD", "scm"),
        "HOST": env("POSTGRES_HOST", "localhost"),
        "PORT": env("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": 60,
    }
}

AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]

# ── 비밀번호 규칙 ─────────────────────────────────────────────
PASSWORD_MIN_LENGTH = int(env("PASSWORD_MIN_LENGTH", "10"))
PASSWORD_HISTORY_COUNT = int(env("PASSWORD_HISTORY_COUNT", "3"))
# 0이면 만료 없음
PASSWORD_MAX_AGE_DAYS = int(env("PASSWORD_MAX_AGE_DAYS", "180"))

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": PASSWORD_MIN_LENGTH},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "accounts.validators.CharacterClassValidator"},
    {"NAME": "accounts.validators.PasswordHistoryValidator"},
]

# ── 로그인 잠금 (django-axes) ─────────────────────────────────
AXES_FAILURE_LIMIT = int(env("LOGIN_FAILURE_LIMIT", "5"))
AXES_COOLOFF_TIME = timedelta(minutes=int(env("LOGIN_LOCK_MINUTES", "30")))
# 계정(아이디) 기준 잠금. 사내 사용자는 같은 공인 IP를 쓰므로 IP 기준 잠금은 하지 않음
AXES_LOCKOUT_PARAMETERS = ["username"]
SILENCED_SYSTEM_CHECKS = ["axes.W006"]
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_TEMPLATE = "accounts/locked.html"
AXES_CLIENT_IP_CALLABLE = "accounts.ip.client_ip"
AXES_VERBOSE = False

# ── 세션 ──────────────────────────────────────────────────────
SESSION_COOKIE_AGE = int(env("SESSION_IDLE_MINUTES", "30")) * 60
SESSION_SAVE_EVERY_REQUEST = True  # 마지막 동작 기준으로 30분
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "dashboard:home"
LOGOUT_REDIRECT_URL = "accounts:login"

# ── HTTPS (운영) ──────────────────────────────────────────────
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = env_bool("DJANGO_SSL_REDIRECT", True)
    SECURE_HSTS_SECONDS = int(env("DJANGO_HSTS_SECONDS", "31536000"))
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "same-origin"
    X_FRAME_OPTIONS = "DENY"
    SECURE_REDIRECT_EXEMPT = [r"^healthz$"]

LANGUAGE_CODE = "ko-kr"
TIME_ZONE = "Asia/Seoul"
USE_I18N = True
USE_TZ = True

# 올린 파일(도면). 웹에 바로 공개하지 않고, 권한을 확인한 뒤 앱이 내려줌
MEDIA_ROOT = Path(env("MEDIA_ROOT", str(BASE_DIR / "var" / "media")))
DRAWING_MAX_MB = int(env("DRAWING_MAX_MB", "50"))
DRAWING_EXTENSIONS = env_list(
    "DRAWING_EXTENSIONS", ".pdf,.dwg,.dxf,.png,.jpg,.jpeg,.tif,.tiff,.step,.stp,.igs,.iges,.zip"
)
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
        if not DEBUG
        else "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ── SAP 연동 ─────────────────────────────────────────────────
# mock: 테스트 데이터 파일 / hana: 실제 HANA (읽기 전용)
SAP_SOURCE = env("SAP_SOURCE", "mock")
SAP_MOCK_DATA_PATH = Path(env("SAP_MOCK_DATA_PATH", str(BASE_DIR / "var" / "mock_sap.json")))
SAP_INITIAL_DAYS = int(env("SAP_INITIAL_DAYS", "365"))
SAP_SYNC_INTERVAL_SECONDS = int(env("SAP_SYNC_INTERVAL_SECONDS", "300"))
# 품목 마스터 등록정보 중 "조립" 표시로 쓰는 칸 번호 (체크된 품목의 생산오더는 조립, 생산순서에서 뺌. 품종 목록에도 안 나옴)
SAP_ASSEMBLY_PROPERTY = int(env("SAP_ASSEMBLY_PROPERTY") or "64")

# 생산실적 (읽기 전용): mssql = MES DB, sap = ERP 생산입고, mock = 테스트 데이터, none = 끔.
# 비워 두면 SAP_SOURCE가 mock이면 mock, MES_HOST가 있으면 mssql, 아니면 sap
MES = {
    "HOST": env("MES_HOST", ""),
    "PORT": int(env("MES_PORT") or "1433"),
    "DB": env("MES_DB", ""),
    "USER": env("MES_USER", ""),
    "PASSWORD": env("MES_PASSWORD", ""),
    "TDS_VERSION": env("MES_TDS_VERSION", ""),
    "RESULT_TABLE": env("MES_RESULT_TABLE", ""),
    "COL_DATE": env("MES_COL_DATE", ""),
    "COL_ITEM": env("MES_COL_ITEM", ""),
    "COL_QTY": env("MES_COL_QTY", ""),
    "COL_NAME": env("MES_COL_NAME", ""),
    "COL_UNIT": env("MES_COL_UNIT", ""),
    "DATE_FORMAT": env("MES_DATE_FORMAT", ""),
    "FILTER": env("MES_FILTER", ""),
    "JOIN_TABLE": env("MES_JOIN_TABLE", ""),
    "JOIN_KEY": env("MES_JOIN_KEY", ""),
}
# 더 읽을 실적 (선택): 같은 MES DB의 다른 테이블을 MES_EXTRA_*로 하나 더 읽어 합침
# (예: 생산입고에 안 들어가는 MES 자체 작업지시 완료분)
MES_EXTRA = {k: env(f"MES_EXTRA_{k}", "") for k in
             ("RESULT_TABLE", "COL_DATE", "COL_ITEM", "COL_QTY", "COL_NAME", "COL_UNIT", "DATE_FORMAT", "FILTER",
              "JOIN_TABLE", "JOIN_KEY")}
MES["EXTRA"] = [MES_EXTRA] if MES_EXTRA["RESULT_TABLE"] else []
MES_SOURCE = (env("MES_SOURCE") or "").strip() or (
    "mock" if SAP_SOURCE == "mock" else "mssql" if MES["HOST"] and MES["RESULT_TABLE"] else "sap")
# 생산오더 불일치: ERP 릴리즈 생산오더와 MES 작업지시(DOCENTRY = ERP DocEntry)를 동기화 때마다 맞춰 봄
MES_WO_TABLE = env("MES_WO_TABLE", "dbo.P_WO")
MES_WO_DONE_STATUS = env("MES_WO_DONE_STATUS", "060")  # MES 작업지시 완료 상태 (쉼표로 여러 개)
MES_ORDER_CHECK = env_bool("MES_ORDER_CHECK", bool(MES["HOST"]) or SAP_SOURCE == "mock")
SAP_SYNC_ALERT_FAILURES = 3
HANA = {
    "HOST": env("HANA_HOST", ""),
    "PORT": int(env("HANA_PORT", "30015")),
    "USER": env("HANA_USER", ""),
    "PASSWORD": env("HANA_PASSWORD", ""),
    "SCHEMA": env("HANA_SCHEMA", ""),
    "ENCRYPT": env_bool("HANA_ENCRYPT", True),
    "SSL_VALIDATE_CERTIFICATE": env_bool("HANA_SSL_VALIDATE", False),
}
# 작업지시(OWOR)에서 외주업체 거래처코드를 담은 열. OWOR.CardCode는 고객이라 쓰지 않음 (HYPT08에서 확인)
SAP_WORK_ORDER_VENDOR_FIELD = env("SAP_WORK_ORDER_VENDOR_FIELD", "U_OSBPCD")
# 품목 규격 열. 회사 DB에는 따로 없고 품목명에 들어 있어 기본은 빈 값
SAP_ITEM_SPEC_FIELD = env("SAP_ITEM_SPEC_FIELD", "")

# SAP 입고(OPDN)는 처음에 이 기간만 읽음. 납품서 맞춤과 업체 평가(납기 준수율·불량률)에 씀.
# 이미 60일만 복사한 서버는 'python manage.py sync_sap --full'을 한 번 돌리면 1년치가 들어옴
SAP_RECEIPT_INITIAL_DAYS = int(env("SAP_RECEIPT_INITIAL_DAYS", "365"))
# 구매 MRP가 읽는 품목 마스터(OITM) 열. 회사에서 사용자 필드(U_...)에 넣어 두었다면 .env에서 바꿉니다.
SAP_ITEM_VENDOR_FIELD = env("SAP_ITEM_VENDOR_FIELD", "CardCode")  # 기본 공급업체
SAP_ITEM_MOQ_FIELD = env("SAP_ITEM_MOQ_FIELD", "MinOrdrQty")  # 최소 주문 수량(MOQ)
SAP_ITEM_MULTIPLE_FIELD = env("SAP_ITEM_MULTIPLE_FIELD", "OrdrMulti")  # 주문 배수 (비워 두면 안 씀)
SAP_ITEM_LEAD_FIELD = env("SAP_ITEM_LEAD_FIELD", "LeadTime")  # 제작기간(리드타임, 일)
SAP_ITEM_PRICE_FIELD = env("SAP_ITEM_PRICE_FIELD", "LastPurPrc")  # 최근 구매단가
# 자동 발주 제안: 사용량으로 보는 재고 거래 유형(OINM.TransType). 60 출고(생산 출고 포함), 15 납품, 13 AR 송장
SAP_USAGE_TRANS_TYPES = [t.strip() for t in env("SAP_USAGE_TRANS_TYPES", "60,15,13").split(",") if t.strip()]
# 업체 평가: 구매 반품(ORPD)을 처음 몇 일치 가져올지
SAP_RETURN_INITIAL_DAYS = int(env("SAP_RETURN_INITIAL_DAYS", "365"))
# 직접 입고 확인한 납품서는 SAP 입고가 들어올 때까지 이 기간 동안 잔량에서 빼 둠
DELIVERY_MANUAL_RECEIVE_HOLD_DAYS = int(env("DELIVERY_MANUAL_RECEIVE_HOLD_DAYS", "14"))

# ── 메일 ──
# 메일 서버 정보가 없으면(EMAIL_HOST 비움) 보내지 않고 화면 로그에만 찍음
SITE_URL = env("SITE_URL", "https://localhost")
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = int(env("EMAIL_PORT", "465"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", True)
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", False) and not EMAIL_USE_SSL
EMAIL_TIMEOUT = 20
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend" if EMAIL_HOST else "django.core.mail.backends.console.EmailBackend"
)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", EMAIL_HOST_USER or "scm@localhost")
MAIL_COMPANY_NAME = env("MAIL_COMPANY_NAME", "HYPT")
MAIL_NOTIFY_NEW_PO = env_bool("MAIL_NOTIFY_NEW_PO", True)
MAIL_MAX_ATTEMPTS = int(env("MAIL_MAX_ATTEMPTS", "5"))
# 카카오 알림톡: 발송 대행사 계약 전에는 비워 둠 (log = 보내지 않고 로그만). notify/kakao.py 참고
KAKAO_PROVIDER = env("KAKAO_PROVIDER", "")
# 매일 알림(납기 임박·지연, 미확인 발주)을 보내는 시각(시)
ALERT_DAILY_HOUR = int(env("ALERT_DAILY_HOUR", "8"))
ALERT_VENDOR_DAILY = env_bool("ALERT_VENDOR_DAILY", False)  # 외주업체에 납기 임박·지연 메일을 매일 보낼지
ALERT_DUE_SOON_DAYS = int(env("ALERT_DUE_SOON_DAYS", "3"))  # 납기 며칠 전에 업체에 알릴지
ALERT_UNCONFIRMED_DAYS = int(env("ALERT_UNCONFIRMED_DAYS", "2"))  # 발주 후 며칠 동안 업체가 확인하지 않으면 구매담당에게
ALERT_CONTRACT_DAYS = int(env("ALERT_CONTRACT_DAYS", "30"))  # 계약 화면의 "곧 만료" 표시 기준(일). 만료 메일은 보내지 않음
AUTO_SUGGEST_DAILY = env_bool("AUTO_SUGGEST_DAILY", True)  # 매일 알림 때 자동 발주 제안도 하나 만듦

# 화면 상단 '시범 운영' 안내
SHOW_PILOT_BANNER = env_bool("SHOW_PILOT_BANNER", True)
# 확인 안 된 발주를 '지연'으로 보는 기준 일수
UNCONFIRMED_ALERT_DAYS = 3

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
}
