from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class Role(models.TextChoices):
    PURCHASER = "purchaser", "구매관리자"
    PRODUCTION = "production", "생산관리자"
    VENDOR = "vendor", "외주업체"
    ADMIN = "admin", "시스템관리자"


class User(AbstractUser):
    """새 SCM 사용자. 아이디는 사업자번호가 아니라 이메일이나 관리자가 정한 값."""

    role = models.CharField("역할", max_length=20, choices=Role.choices, default=Role.VENDOR)
    display_name = models.CharField("이름", max_length=100, blank=True)
    phone = models.CharField("연락처", max_length=40, blank=True)
    partners = models.ManyToManyField(
        "sap.BusinessPartner",
        verbose_name="연결된 거래처",
        blank=True,
        related_name="users",
    )
    can_approve = models.BooleanField(
        "구매 승인권자", default=False,
        help_text="구매 MRP·자동 발주 제안 초안을 승인합니다. 승인권자가 한 명이라도 있으면 승인을 받아야 '발주 완료'로 바꿀 수 있습니다.")
    notify_kakao = models.BooleanField(
        "카카오 알림톡 받기", default=False, help_text="연락처(휴대폰)로 알림톡도 받습니다. 메일은 이메일이 있으면 항상 갑니다.")
    must_change_password = models.BooleanField("다음 로그인 때 비밀번호 변경", default=True)
    password_changed_at = models.DateTimeField("비밀번호 변경 시각", null=True, blank=True)

    class Meta:
        verbose_name = "사용자"
        verbose_name_plural = "사용자"

    def __str__(self):
        return f"{self.get_name()} ({self.username})"

    def get_name(self):
        return self.display_name or self.get_full_name() or self.username

    # 역할 판단
    @property
    def is_purchaser(self):
        return self.role == Role.PURCHASER

    @property
    def is_vendor(self):
        """외주업체: 발주(공급)와 작업지시(생산)를 모두 받는 협력사"""
        return self.role == Role.VENDOR

    @property
    def is_production(self):
        """생산관리자: 구매관리자와 같은 화면을 보지만 조회만 한다 (발주·등록·수정·처리 버튼 없음)."""
        return self.role == Role.PRODUCTION

    @property
    def sees_all_partners(self):
        """모든 업체의 발주·납품·NCR·견적을 보는 내부 사용자 (구매관리자, 생산관리자)."""
        return self.role in (Role.PURCHASER, Role.PRODUCTION)

    @property
    def is_scm_admin(self):
        return self.role == Role.ADMIN

    @property
    def partner_codes(self):
        if not hasattr(self, "_partner_codes"):
            self._partner_codes = list(self.partners.values_list("card_code", flat=True))
        return self._partner_codes

    def password_expired(self):
        max_age = settings.PASSWORD_MAX_AGE_DAYS
        if not max_age or not self.password_changed_at:
            return False
        return (timezone.now() - self.password_changed_at).days >= max_age


class PasswordHistory(models.Model):
    """최근 비밀번호 재사용 금지용. 해시만 저장."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="password_history")
    password = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class LoginEvent(models.Model):
    """로그인 이력: 성공, 실패, 잠김, 로그아웃."""

    class Kind(models.TextChoices):
        SUCCESS = "success", "로그인 성공"
        FAILED = "failed", "로그인 실패"
        LOCKED = "locked", "계정 잠김"
        LOGOUT = "logout", "로그아웃"

    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="login_events")
    username = models.CharField("입력한 아이디", max_length=150, db_index=True)
    kind = models.CharField(max_length=10, choices=Kind.choices, db_index=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-at"]
        verbose_name = "로그인 이력"
        verbose_name_plural = "로그인 이력"


class ActivityLog(models.Model):
    """주요 동작 기록: 발주 확인·취소, 계정 생성·변경, 잠금 해제 등."""

    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="activities")
    action = models.CharField("동작", max_length=50, db_index=True)
    target = models.CharField("대상", max_length=200, blank=True)
    detail = models.JSONField("내용", default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-at"]
        verbose_name = "활동 기록"
        verbose_name_plural = "활동 기록"
