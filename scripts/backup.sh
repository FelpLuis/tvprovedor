#!/usr/bin/env bash
# Backup do banco (pg_dump formato custom) e das mídias.
# Uso: sudo /opt/updown-digital/app/scripts/backup.sh
# Agendamento sugerido (cron do root): 30 2 * * * /opt/updown-digital/app/scripts/backup.sh >> /var/log/updown-digital-backup.log 2>&1
#
# Espaço em disco:
# - mídias: cópia espelho em $DEST/storage (rsync). Os arquivos de mídia nunca mudam (nome = hash), então
#   cada backup só copia os arquivos novos — não um .tar.gz inteiro a cada atualização.
# - banco: mantém os $UDS_BACKUP_KEEP (padrão 5) dumps mais recentes.
# - antes de começar confere o espaço livre; sem espaço, para sem gravar nada (não enche o disco).
set -euo pipefail
umask 077

BASE="${UDS_BASE:-/opt/updown-digital}"
DEST="${UDS_BACKUP_DIR:-/var/backups/updown-digital}"
KEEP="${UDS_BACKUP_KEEP:-5}"
MEDIA="${UDS_BACKUP_MEDIA:-1}"           # 0 = não copia as mídias
MIN_FREE_MB="${UDS_BACKUP_MIN_FREE_MB:-1024}"  # espaço que sempre fica livre no disco
ENV_FILE="$BASE/.env"
STAMP="$(date +%Y%m%d-%H%M%S)"

[ -r "$ENV_FILE" ] || { echo "Arquivo $ENV_FILE não encontrado"; exit 1; }
DB_URL="$(grep -E '^UDS_DATABASE_URL=' "$ENV_FILE" | cut -d= -f2-)"
STORAGE="$(grep -E '^UDS_STORAGE_DIR=' "$ENV_FILE" | cut -d= -f2- || true)"
STORAGE="${STORAGE:-$BASE/storage}"
# pg_dump entende URLs postgresql:// (remove o "+psycopg" do SQLAlchemy)
PG_URL="${DB_URL/postgresql+psycopg:/postgresql:}"

install -d -m 0700 "$DEST"

free_mb() { df -Pm "$DEST" | awk 'NR==2 {print $4}'; }

# arquivos pela metade (falha, disco cheio) nunca ficam para trás
PARTIAL=""
cleanup() { [ -n "$PARTIAL" ] && rm -f "$PARTIAL"; }
trap cleanup EXIT

# 1) limpeza: backups antigos no formato anterior (.tar.gz das mídias) ocupam muito espaço
OLD_TARS=$(ls -1t "$DEST"/storage-*.tar.gz 2>/dev/null || true)
if [ -n "$OLD_TARS" ]; then
  echo "[$(date)] removendo backups de mídia no formato antigo (.tar.gz) — passam a ficar em $DEST/storage"
  echo "$OLD_TARS" | xargs -r rm -v
fi

# 2) banco
echo "[$(date)] espaço livre em $DEST: $(free_mb) MB"
DB_MB=$(psql "$PG_URL" -Atc "select pg_database_size(current_database())/1048576" 2>/dev/null || echo 100)
if [ "$(free_mb)" -lt $(( MIN_FREE_MB + DB_MB )) ]; then
  echo "ERRO: pouco espaço livre para o backup do banco (precisa de ~$(( MIN_FREE_MB + DB_MB )) MB). Libere espaço e tente de novo."
  exit 1
fi
echo "[$(date)] backup do banco..."
PARTIAL="$DEST/db-$STAMP.dump"
pg_dump --format=custom --no-owner --file="$PARTIAL" "$PG_URL"
PARTIAL=""
cp "$ENV_FILE" "$DEST/env-$STAMP" && chmod 600 "$DEST/env-$STAMP"

# 3) mídias: só o que é novo
if [ "$MEDIA" = "1" ]; then
  install -d -m 0700 "$DEST/storage"
  if command -v rsync >/dev/null 2>&1; then
    NEED_MB=$(rsync -a --delete --dry-run --stats "$STORAGE/media" "$STORAGE/thumbnails" "$DEST/storage/" 2>/dev/null \
      | awk -F': ' '/Total transferred file size/ {gsub(/[^0-9]/,"",$2); print int($2/1048576)}')
    NEED_MB="${NEED_MB:-0}"
    if [ "$(free_mb)" -lt $(( MIN_FREE_MB + NEED_MB )) ]; then
      echo "ERRO: pouco espaço livre para copiar as mídias novas (~$NEED_MB MB + reserva de $MIN_FREE_MB MB)."
      echo "      Libere espaço, aponte UDS_BACKUP_DIR para outro disco, ou rode com UDS_BACKUP_MEDIA=0."
      exit 1
    fi
    echo "[$(date)] mídias: copiando $NEED_MB MB novos para $DEST/storage"
    rsync -a --delete "$STORAGE/media" "$STORAGE/thumbnails" "$DEST/storage/"
  else
    echo "[$(date)] AVISO: rsync não instalado (apt install rsync); mídias não copiadas neste backup."
  fi
else
  echo "[$(date)] mídias: não copiadas (UDS_BACKUP_MEDIA=0)"
fi

# 4) retenção: só os $KEEP mais recentes
for pat in 'db-*.dump' 'env-*'; do
  ls -1t "$DEST"/$pat 2>/dev/null | tail -n +$(( KEEP + 1 )) | xargs -r rm -v
done
echo "[$(date)] uso: $(du -sh "$DEST" | cut -f1) em $DEST · livre: $(free_mb) MB"
echo "[$(date)] concluído: $DEST/db-$STAMP.dump"
