import secrets
import string

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.password_validation import validate_password

from sap.models import BusinessPartner

from .models import Role, User


class LoginForm(AuthenticationForm):
    error_messages = {
        "invalid_login": "아이디 또는 비밀번호가 맞지 않습니다. 5번 연속 틀리면 30분 동안 잠깁니다.",
        "inactive": "사용 중지된 계정입니다. 관리자에게 문의해 주세요.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "아이디"
        self.fields["password"].label = "비밀번호"


def temp_password(length=14):
    """규칙을 만족하는 임시 비밀번호."""
    alphabet = string.ascii_letters + string.digits
    while True:
        core = [secrets.choice(alphabet) for _ in range(length - 2)]
        pw = "".join(core) + secrets.choice("!@#$%^*") + secrets.choice(string.digits)
        if any(c.isalpha() for c in pw):
            return pw


class UserForm(forms.ModelForm):
    partners = forms.ModelMultipleChoiceField(
        label="연결할 거래처",
        queryset=BusinessPartner.objects.filter(active=True).order_by("card_name"),
        required=False,
        widget=forms.SelectMultiple(attrs={"size": 10, "id": "id_partners"}),
        help_text="외주업체 계정은 반드시 하나 이상 연결해야 합니다. 위 칸에 회사명이나 거래처코드를 쳐서 찾고, 클릭해서 고르세요.",
    )

    class Meta:
        model = User
        fields = ["username", "display_name", "email", "phone", "role", "partners", "can_approve", "notify_kakao", "is_active"]
        labels = {"username": "아이디", "email": "이메일", "is_active": "사용"}
        help_texts = {"username": "이메일이나 영문 아이디. 사업자번호는 쓰지 마세요."}

    def clean(self):
        data = super().clean()
        role = data.get("role")
        partners = data.get("partners")
        if role == Role.VENDOR and not partners:
            self.add_error("partners", "외주업체 계정은 거래처를 하나 이상 연결해야 합니다.")
        if role in (Role.PURCHASER, Role.ADMIN, Role.PRODUCTION) and partners:
            self.add_error("partners", "내부 사용자는 거래처를 연결하지 않습니다.")
        if data.get("can_approve") and role == Role.VENDOR:
            self.add_error("can_approve", "외주업체 계정은 승인권자가 될 수 없습니다.")
        if data.get("can_approve") and role == Role.PRODUCTION:
            self.add_error("can_approve", "생산관리자는 조회만 하므로 승인권자가 될 수 없습니다.")
        if data.get("notify_kakao") and not (data.get("phone") or "").strip():
            self.add_error("phone", "알림톡을 받으려면 휴대폰 번호를 넣어 주세요.")
        username = data.get("username", "")
        if username.replace("-", "").isdigit() and len(username.replace("-", "")) == 10:
            self.add_error("username", "사업자번호 형태의 아이디는 쓸 수 없습니다.")
        return data


class SetOwnPasswordForm(forms.Form):
    old_password = forms.CharField(label="지금 비밀번호", widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))
    new_password1 = forms.CharField(label="새 비밀번호", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    new_password2 = forms.CharField(label="새 비밀번호 확인", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_old_password(self):
        pw = self.cleaned_data["old_password"]
        if not self.user.check_password(pw):
            raise forms.ValidationError("지금 비밀번호가 맞지 않습니다.")
        return pw

    def clean(self):
        data = super().clean()
        p1, p2 = data.get("new_password1"), data.get("new_password2")
        if p1 and p2 and p1 != p2:
            self.add_error("new_password2", "두 비밀번호가 같지 않습니다.")
        elif p1:
            try:
                validate_password(p1, self.user)
            except forms.ValidationError as e:
                self.add_error("new_password1", e)
        return data

    def save(self):
        self.user.set_password(self.cleaned_data["new_password1"])
        self.user.must_change_password = False
        self.user.save()
        return self.user


class AdminSetPasswordForm(forms.Form):
    """시스템관리자가 다른 사용자의 비밀번호를 직접 정한다. 지금 비밀번호는 묻지 않는다."""

    new_password1 = forms.CharField(label="새 비밀번호", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    new_password2 = forms.CharField(label="새 비밀번호 확인", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    must_change = forms.BooleanField(label="다음 로그인 때 사용자가 비밀번호를 바꾸게 하기", required=False, initial=True)

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean(self):
        data = super().clean()
        p1, p2 = data.get("new_password1"), data.get("new_password2")
        if p1 and p2 and p1 != p2:
            self.add_error("new_password2", "두 비밀번호가 같지 않습니다.")
        elif p1:
            try:
                validate_password(p1, self.user)
            except forms.ValidationError as e:
                self.add_error("new_password1", e)
        return data

    def save(self):
        self.user.set_password(self.cleaned_data["new_password1"])
        self.user.must_change_password = self.cleaned_data["must_change"]
        self.user.save()
        return self.user
