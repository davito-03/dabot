#!/usr/bin/env bash
# Despliega /root/dabot (git) en /opt/dabot con comprobaciones y vuelta atrás automática.
#
#   scripts/deploy.sh            comprobaciones + copia + rebuild + verificación
#   scripts/deploy.sh --dj       además recrea los 4 workers de /opt/dabot-dj
#   scripts/deploy.sh --check    solo las comprobaciones (no toca producción)
#   --skip-tests                 no ejecuta pytest (ruff y JS sí)
#   --allow-dirty                despliega aunque haya cambios sin commitear
#
# Si el bot o la API no arrancan sanos, restaura el código y las imágenes anteriores.
set -euo pipefail
export LC_ALL=C  # sort y comm deben usar el mismo orden

REPO="${REPO:-/root/dabot}"
PROD="${PROD:-/opt/dabot}"
DJ_DIR="${DJ_DIR:-/opt/dabot-dj}"
BACKUP_DIR="${BACKUP_DIR:-/opt/backups/dabot-deploys}"
KEEP_BACKUPS=10
HEALTH_TIMEOUT=180

DO_DJ=0; CHECK_ONLY=0; SKIP_TESTS=0; ALLOW_DIRTY=0
for arg in "$@"; do
  case "$arg" in
    --dj) DO_DJ=1 ;;
    --check) CHECK_ONLY=1 ;;
    --skip-tests) SKIP_TESTS=1 ;;
    --allow-dirty) ALLOW_DIRTY=1 ;;
    -h|--help) sed -n 2,10p "$0"; exit 0 ;;
    *) echo "Opción desconocida: $arg" >&2; exit 2 ;;
  esac
done

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
ok()   { printf '\033[32m✔ %s\033[0m\n' "$*"; }
fail() { printf '\033[31m✘ %s\033[0m\n' "$*" >&2; }

cd "$REPO"

# ---------------------------------------------------------------- comprobaciones
step "Comprobaciones"
if [[ $ALLOW_DIRTY -eq 0 && -n "$(git status --porcelain)" ]]; then
  fail "Hay cambios sin commitear en $REPO (usa --allow-dirty para desplegarlos igualmente)."
  git status --short | head -20
  exit 1
fi
COMMIT="$(git rev-parse --short HEAD)"

ruff check --no-cache --quiet . || { fail "ruff encontró errores"; exit 1; }
ok "ruff (errores de sintaxis y nombres indefinidos)"
python3 scripts/check_js.py "$REPO" >/dev/null || {
  python3 scripts/check_js.py "$REPO"; fail "Hay errores de JavaScript"; exit 1; }
ok "sintaxis de todo el JavaScript"
node scripts/check_handlers.js "$REPO" >/dev/null || {
  node scripts/check_handlers.js "$REPO"; fail "Hay handlers data-on* que actions.js no entiende"; exit 1; }
ok "handlers data-on* (sin JavaScript inline)"

if [[ $SKIP_TESTS -eq 0 ]]; then
  IMAGE="$(docker image inspect dabot-bot:latest >/dev/null 2>&1 && echo dabot-bot:latest || echo python:3.11-slim)"
  if docker run --rm -v "$REPO":/src:ro --entrypoint sh "$IMAGE" -c \
      "cp -r /src /tmp/w && cd /tmp/w && pip install -q pytest pytest-asyncio >/dev/null 2>&1 && python -m pytest -o addopts='' -q -p no:cacheprovider -W ignore tests" \
      > /tmp/dabot-deploy-tests.log 2>&1; then
    ok "tests: $(grep -Eo '[0-9]+ passed[^ ]*( [0-9]+ skipped)?' /tmp/dabot-deploy-tests.log | tail -1)"
  else
    tail -30 /tmp/dabot-deploy-tests.log; fail "Fallan los tests (log completo: /tmp/dabot-deploy-tests.log)"; exit 1
  fi
fi

if [[ $CHECK_ONLY -eq 1 ]]; then ok "Solo comprobaciones: todo bien ($COMMIT)"; exit 0; fi

# ---------------------------------------------------------------- copia de seguridad
step "Copia de seguridad de producción"
TS="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$BACKUP_DIR"; chmod 700 "$BACKUP_DIR"
BACKUP="$BACKUP_DIR/$TS.tgz"
tar -C "$(dirname "$PROD")" -czf "$BACKUP" \
  --exclude="$(basename "$PROD")/data" --exclude="$(basename "$PROD")/logs" \
  --exclude="$(basename "$PROD")/vault" --exclude='*/__pycache__' "$(basename "$PROD")"
chmod 600 "$BACKUP"
docker tag dabot-bot:latest dabot-bot:previous
docker tag dabot-api:latest dabot-api:previous
ls -1t "$BACKUP_DIR"/*.tgz | tail -n +$((KEEP_BACKUPS + 1)) | xargs -r rm -f
ok "código en $BACKUP; imágenes actuales etiquetadas :previous"

OLD_MANIFEST="$PROD/.deploy-manifest"
NEW_MANIFEST="$(mktemp)"
git ls-files --cached --others --exclude-standard \
  | grep -vE '^(configs/[^/]+\.yaml|\.github/|\.agents/)' \
  | grep -vE '(^|/)[^/]*\.bak(-|$)' > "$NEW_MANIFEST"
git ls-files configs/default.yaml >> "$NEW_MANIFEST"

rollback() {
  fail "$1 — restaurando la versión anterior"
  # Quitar ficheros que añadió este despliegue y restaurar el código anterior.
  if [[ -f "$OLD_MANIFEST.prev" ]]; then
    comm -13 <(sort "$OLD_MANIFEST.prev") <(sort "$NEW_MANIFEST") | while read -r f; do rm -f "$PROD/$f"; done
  fi
  tar -C "$(dirname "$PROD")" -xzf "$BACKUP"
  docker tag dabot-bot:previous dabot-bot:latest
  docker tag dabot-api:previous dabot-api:latest
  (cd "$PROD" && docker compose up -d --no-build --force-recreate)
  fail "Revertido a la versión anterior. Revisa: docker logs dabot-bot / dabot-api"
  exit 1
}

# ---------------------------------------------------------------- copia de código
step "Copiando $COMMIT a $PROD"
[[ -f "$OLD_MANIFEST" ]] && cp "$OLD_MANIFEST" "$OLD_MANIFEST.prev"
rsync -a --files-from="$NEW_MANIFEST" "$REPO"/ "$PROD"/
REMOVED=0
if [[ -f "$OLD_MANIFEST" ]]; then
  while read -r f; do
    [[ -n "$f" && -f "$PROD/$f" ]] && { rm -f "$PROD/$f"; REMOVED=$((REMOVED + 1)); }
  done < <(comm -23 <(sort "$OLD_MANIFEST") <(sort "$NEW_MANIFEST"))
fi
cp "$NEW_MANIFEST" "$OLD_MANIFEST"
echo "$COMMIT $(date -Is)" > "$PROD/.deployed-commit"
ok "$(wc -l < "$NEW_MANIFEST") ficheros sincronizados, $REMOVED retirados"

# ---------------------------------------------------------------- build + arranque
step "Construyendo y reiniciando bot y API"
START_EPOCH="$(date +%s)"
(cd "$PROD" && docker compose build -q) || rollback "Falló el build"
(cd "$PROD" && docker compose up -d) || rollback "Falló docker compose up"

step "Verificando salud (máx. ${HEALTH_TIMEOUT}s)"
healthy() { [[ "$(docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null)" == "healthy" ]]; }
started_after() {
  local s; s="$(docker inspect -f '{{.State.StartedAt}}' "$1")"
  [[ "$(date -d "$s" +%s)" -ge "$START_EPOCH" ]]
}
deadline=$((START_EPOCH + HEALTH_TIMEOUT))
until started_after dabot-bot && started_after dabot-api && healthy dabot-bot && healthy dabot-api \
      && docker logs --since "$START_EPOCH" dabot-bot 2>&1 | grep -q 'Logged in as'; do
  [[ $(date +%s) -gt $deadline ]] && rollback "Bot o API no quedaron sanos a tiempo"
  sleep 3
done
PORT="$(grep -E '^PORT=' "$PROD/.env" 2>/dev/null | cut -d= -f2 || true)"; PORT="${PORT:-8090}"
for path in /healthz / "/static/js/dashboard/core.js"; do
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://127.0.0.1:$PORT$path")"
  [[ "$code" == "200" ]] || rollback "GET $path devolvió $code"
done
LOAD_ERRS="$(docker logs --since "$START_EPOCH" dabot-bot 2>&1 | grep -c 'Failed to load extension' || true)"
[[ "$LOAD_ERRS" -eq 0 ]] || rollback "No cargaron $LOAD_ERRS extensiones del bot"
TB="$( { docker logs --since "$START_EPOCH" dabot-bot 2>&1; docker logs --since "$START_EPOCH" dabot-api 2>&1; } | grep -c Traceback || true)"
[[ "$TB" -eq 0 ]] || printf '\033[33m! %s tracebacks en el arranque: revisa docker logs\033[0m\n' "$TB"
ok "bot conectado a Discord, API sana, web respondiendo"

if [[ $DO_DJ -eq 1 ]]; then
  step "Recreando workers DJ"
  (cd "$DJ_DIR" && docker compose up -d)
  sleep 5
  for n in 1 2 3 4; do
    [[ "$(docker inspect -f '{{.State.Running}}' "dabot-dj-$n")" == "true" ]] || { fail "dabot-dj-$n no está en marcha"; exit 1; }
  done
  ok "4 DJ en marcha"
fi

rm -f "$NEW_MANIFEST" "$OLD_MANIFEST.prev"
step "Desplegado $COMMIT ✔"
