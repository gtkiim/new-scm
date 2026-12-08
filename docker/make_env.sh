#!/usr/bin/env bash
# 서버에서 .env를 처음 만듭니다. 비밀 값(SECRET_KEY, DB 비밀번호)은 무작위로 만들어 파일에만 넣고 화면에 보이지 않습니다.
# 사용: ./docker/make_env.sh 192.168.0.148
set -euo pipefail
cd "$(dirname "$0")/.."

ADDR="${1:-}"
if [ -z "$ADDR" ]; then
  echo "사용법: $0 <서버 주소(IP 또는 도메인)>" >&2
  exit 1
fi
if [ -e .env ]; then
  echo ".env가 이미 있습니다. 덮어쓰지 않습니다." >&2
  exit 1
fi

rand() { head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c "$1"; }

umask 077
sed \
  -e "s|^DJANGO_SECRET_KEY=.*|DJANGO_SECRET_KEY=$(rand 60)|" \
  -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(rand 32)|" \
  -e "s|^SCM_DOMAIN=.*|SCM_DOMAIN=${ADDR}|" \
  -e "s|^DJANGO_ALLOWED_HOSTS=.*|DJANGO_ALLOWED_HOSTS=${ADDR}|" \
  -e "s|^DJANGO_CSRF_TRUSTED_ORIGINS=.*|DJANGO_CSRF_TRUSTED_ORIGINS=https://${ADDR}|" \
  .env.example > .env
chmod 600 .env
echo ".env를 만들었습니다 (주소: ${ADDR}, SAP_SOURCE=mock)."
