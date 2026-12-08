import string

from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.core.exceptions import ValidationError


class CharacterClassValidator:
    """영문자, 숫자, 특수문자를 모두 포함해야 함."""

    def validate(self, password, user=None):
        has_letter = any(c.isalpha() and c.isascii() for c in password)
        has_digit = any(c.isdigit() for c in password)
        has_special = any(c in string.punctuation for c in password)
        if not (has_letter and has_digit and has_special):
            raise ValidationError(
                "비밀번호에는 영문자, 숫자, 특수문자가 모두 들어가야 합니다.",
                code="password_character_classes",
            )

    def get_help_text(self):
        return "영문자, 숫자, 특수문자를 모두 넣어 주세요."


class PasswordHistoryValidator:
    """최근 N개 비밀번호(현재 포함) 재사용 금지."""

    def validate(self, password, user=None):
        if user is None or not user.pk:
            return
        count = settings.PASSWORD_HISTORY_COUNT
        if not count:
            return
        if user.password and check_password(password, user.password):
            raise ValidationError("지금 쓰는 비밀번호와 다르게 정해 주세요.", code="password_reused")
        for old in user.password_history.all()[:count]:
            if check_password(password, old.password):
                raise ValidationError(
                    f"최근 {count}번 안에 쓴 비밀번호는 다시 쓸 수 없습니다.", code="password_reused"
                )

    def get_help_text(self):
        return f"최근 {settings.PASSWORD_HISTORY_COUNT}번 안에 쓴 비밀번호는 쓸 수 없습니다."
