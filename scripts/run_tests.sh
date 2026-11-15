#!/usr/bin/env bash
# Ejecuta la suite completa contra PostgreSQL real (pgvector) dentro del contenedor backend.
# Se ejecuta con el UID/GID del usuario para no dejar archivos de root en el bind mount.
# Uso: ./scripts/run_tests.sh [argumentos de pytest]
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose up -d db
docker compose run --rm --no-deps --user "$(id -u):$(id -g)" -e HOME=/tmp backend sh -c "
  until pg_isready -h \${POSTGRES_HOST} -U \${POSTGRES_USER} -d \${POSTGRES_DB} >/dev/null 2>&1; do sleep 1; done
  python backend/manage.py migrate --noinput &&
  python backend/manage.py seed_datos_ti &&
  pytest $*
"
