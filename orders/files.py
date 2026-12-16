"""올린 파일(도면, 견적서) 공통 처리: 형식·크기 확인, 여러 파일 받기, 내려주기."""

import uuid
from pathlib import Path

from django import forms
from django.conf import settings
from django.http import FileResponse
from django.utils import timezone


def random_upload_path(prefix, filename):
    """실제 저장 이름은 추측할 수 없게 무작위로. 원래 이름은 모델에 따로 보관."""
    return f"{prefix}/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"


def rfq_upload_to(instance, filename):
    return random_upload_path("rfq", filename)


def rfq_reply_upload_to(instance, filename):
    return random_upload_path("rfq_reply", filename)


def validate_upload(f):
    ext = Path(f.name).suffix.lower()
    if ext not in settings.DRAWING_EXTENSIONS:
        raise forms.ValidationError(
            f"{f.name}: 올릴 수 없는 파일 형식입니다. 가능한 형식: {', '.join(settings.DRAWING_EXTENSIONS)}"
        )
    if f.size > settings.DRAWING_MAX_MB * 1024 * 1024:
        raise forms.ValidationError(f"{f.name}: 파일은 {settings.DRAWING_MAX_MB}MB까지 올릴 수 있습니다.")
    return f


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    """파일 여러 개를 한 번에 받는 칸."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={"accept": ",".join(settings.DRAWING_EXTENSIONS)}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single = super().clean
        if isinstance(data, (list, tuple)):
            files = [single(d, initial) for d in data if d]
        else:
            files = [single(data, initial)] if data else []
        if self.required and not files:
            raise forms.ValidationError("파일을 하나 이상 올려 주세요.")
        for f in files:
            validate_upload(f)
        return files


def download(fileobj, name):
    resp = FileResponse(fileobj.open("rb"), as_attachment=True, filename=name)
    resp["X-Content-Type-Options"] = "nosniff"
    return resp


def ncr_upload_to(instance, filename):
    return random_upload_path("ncr", filename)
