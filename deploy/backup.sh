#!/bin/sh
# Backup do banco de produção: gera backups/mensalize-AAAA-MM-DD-HHMM.sql.gz
# e apaga os com mais de 14 dias. Rode da pasta do projeto, no servidor.
# Agende todo dia às 3h com "crontab -e":
#   0 3 * * * cd /caminho/do/mensalize && sh deploy/backup.sh >> backups/backup.log 2>&1
# Restaurar (apaga o que está no banco!):
#   gunzip -c backups/ARQUIVO.sql.gz | docker compose -f docker-compose.prod.yml exec -T db psql -U mensalize -d mensalize
set -eu
mkdir -p backups
arquivo="backups/mensalize-$(date +%Y-%m-%d-%H%M).sql.gz"
docker compose -f docker-compose.prod.yml exec -T db pg_dump -U mensalize --clean --if-exists mensalize | gzip > "$arquivo.tmp"
mv "$arquivo.tmp" "$arquivo"
find backups -name 'mensalize-*.sql.gz' -mtime +14 -delete
echo "$(date '+%Y-%m-%d %H:%M') backup ok: $arquivo ($(du -h "$arquivo" | cut -f1))"
