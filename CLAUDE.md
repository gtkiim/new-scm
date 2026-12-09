# 새 SCM 작업 규칙

- 사용자와는 한국어로 이야기한다.
- SAP B1은 읽기 전용이다. SCM에서 SAP에 어떤 데이터도 쓰지 않는다.
- 비밀번호, 토큰 같은 비밀 값은 서버의 `.env`에만 둔다. 채팅으로 받지 않는다.
- 서버 앱 경로는 `/srv/scm/app`, 반영은 `cd /srv/scm/app && git pull && docker compose up -d --build`.

## 사용 설명서는 기능과 함께 고친다

화면이나 기능을 만들거나 바꾸면 같은 커밋에서 설명서도 고친다.

- 본문: `templates/help/vendor.html`(외주업체), `buyer.html`(구매담당), `admin.html`(시스템관리자)
- 화면 캡처: `static/help/img/` (1280x760, 예시 데이터). 바뀐 화면은 다시 캡처한다.
- `dashboard/help.py`의 `UPDATED` 날짜를 바꾼다.
- 앱의 상단 "도움말"과 로그인 화면 링크로 열린다. 외주업체용은 로그인 없이 볼 수 있다.
- `tests/test_help.py`가 설명서에 쓴 이미지가 모두 있는지 확인한다.

## 휴대폰·단말기 화면

- `/m/` (`mobile/`, `templates/mobile/`, `static/css/mobile.css`). PC 화면과 같은 서비스 함수를 쓴다.
- 휴대폰 브라우저는 홈에서 `/m/`으로 자동 이동한다. "PC 화면으로"를 누르면 쿠키로 PC 화면을 유지한다.
- PC 화면을 바꾸면 같은 기능의 모바일 화면도 맞는지 본다. 설명서의 모바일 캡처는 `static/help/img/m-*.png`.
