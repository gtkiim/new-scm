from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "메일 설정 확인용 시험 메일 보내기: python manage.py send_test_mail 받는주소"

    def add_arguments(self, parser):
        parser.add_argument("to")

    def handle(self, to, **opts):
        if not settings.EMAIL_HOST:
            self.stderr.write("EMAIL_HOST가 비어 있어 실제로 보내지 않고 아래에 찍기만 합니다.")
        send_mail(
            f"[{settings.MAIL_COMPANY_NAME}] 새 SCM 시험 메일",
            "새 SCM 메일 설정이 정상입니다. 이 메일에는 답장하지 않아도 됩니다.",
            settings.DEFAULT_FROM_EMAIL,
            [to],
        )
        self.stdout.write(self.style.SUCCESS(f"{to}로 보냈습니다. 받은편지함(또는 스팸함)을 확인해 주세요."))
