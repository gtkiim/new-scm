#!/usr/bin/env bash
# 매일 밤 자체 DB 백업 (crontab 예: 30 2 * * * BACKUP_DIR=/srv/scm/backups /srv/scm/app/docker/backup.sh)
# 14일치 보관. 서버 밖(NAS 등) 복사는 BACKUP_REMOTE_DIR을 설정하면 함께 함.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
DIR="${BACKUP_DIR:-./backups}"
mkdir -p "$DIR"
FILE="$DIR/scm_$(date +%Y%m%d_%H%M).sql.gz"
docker compose exec -T db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip > "$FILE"
# 올린 도면 파일
MEDIA="$DIR/media_$(date +%Y%m%d_%H%M).tar.gz"
docker compose exec -T app tar czf - -C /app/var media > "$MEDIA" 2>/dev/null || true
# 14일 지난 백업 파일 정리
find "$DIR" -maxdepth 1 \( -name 'scm_*.sql.gz' -o -name 'media_*.tar.gz' \) -mtime +14 -print0 | xargs -0 -r rm --
if [ -n "${BACKUP_REMOTE_DIR:-}" ]; then cp "$FILE" "$MEDIA" "$BACKUP_REMOTE_DIR/"; fi
echo "백업 완료: $FILE, $MEDIA"
