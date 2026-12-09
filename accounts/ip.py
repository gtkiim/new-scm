"""접속한 사람의 IP. 로그인 기록과 잠금에 씀.

새 SCM 앞에는 두 길이 있습니다.
- 사내: 브라우저 → Caddy → 앱. Caddy는 밖에서 온 X-Forwarded-For를 믿지 않고 직접 접속한 주소 하나만 넣음
  (그리고 CF-Connecting-IP 헤더는 지움, docker/Caddyfile).
- 외부: 브라우저 → Cloudflare → cloudflared → 앱. Cloudflare가 CF-Connecting-IP에 실제 접속 주소를 넣음.
앱(8000 포트)은 도커 내부망에만 열려 있어 이 두 길로만 들어옵니다.
"""


def client_ip(request):
    meta = request.META
    cf = (meta.get("HTTP_CF_CONNECTING_IP") or "").strip()
    if cf:
        return cf
    xff = (meta.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    return xff or meta.get("REMOTE_ADDR") or None
