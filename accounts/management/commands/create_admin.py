"""서버에서 첫 SCM 관리자 계정을 만듭니다. 비밀번호는 화면에 보이지 않게 직접 입력합니다.

docker compose exec app python manage.py create_admin
"""

import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from accounts.models import Role, User


class Command(BaseCommand):
    help = "SCM 관리자 계정 만들기 (비밀번호는 직접 입력)"

    def handle(self, **opts):
        username = input("아이디: ").strip()
        if not username:
            raise CommandError("아이디를 입력해 주세요.")
        if User.objects.filter(username=username).exists():
            raise CommandError(f"{username} 계정이 이미 있습니다.")
        name = input("이름: ").strip() or username
        user = User(username=username, display_name=name, role=Role.ADMIN, is_staff=True, is_superuser=True)
        for _ in range(3):
            pw = getpass.getpass("비밀번호: ")
            if pw != getpass.getpass("비밀번호 확인: "):
                self.stderr.write("두 비밀번호가 다릅니다.")
                continue
            try:
                validate_password(pw, user)
            except ValidationError as e:
                self.stderr.write(" ".join(e.messages))
                continue
            user.set_password(pw)
            user.must_change_password = False
            user.save()
            self.stdout.write(self.style.SUCCESS(f"관리자 {username} 계정을 만들었습니다."))
            return
        raise CommandError("계정을 만들지 못했습니다.")
