#!/usr/bin/env bash
# Pone en marcha lo que hay en /opt/dabot, con comprobaciones y vuelta atrás automática.
#
#   scripts/deploy.sh            pruebas + imagen nueva + reinicio del bot y la web + verificación
#   scripts/deploy.sh --web      reinicia solo la web (el bot sigue)
#   scripts/deploy.sh --dj       los 4 DJ en vez del bot y la web
#   scripts/deploy.sh --check    solo comprobaciones, no reinicia nada
#   --skip-tests                 no pasa las pruebas largas (las de voz siempre)
#
# La imagen se construye y se prueba con otro nombre: si falla, la que está en marcha ni se toca.
# Si algo no arranca bien, vuelven el código y las imágenes de antes.
set -euo pipefail
export LC_ALL=C

PROD="${PROD:-/opt/dabot}"
DJ_DIR="${DJ_DIR:-/opt/dabot-dj}"
BACKUP_DIR="${BACKUP_DIR:-/opt/backups/dabot-deploys}"
HEALTH_TIMEOUT=180
LOG=/tmp/dabot-deploy-tests.log

DO_DJ=0; WEB=0; CHECK_ONLY=0; SKIP_TESTS=0
for arg in "$@"; do
  case "$arg" in
    --dj) DO_DJ=1 ;;
    --web) WEB=1 ;;
    --check) CHECK_ONLY=1 ;;
    --skip-tests) SKIP_TESTS=1 ;;
    -h|--help) sed -n 2,11p "$0"; exit 0 ;;
    *) echo "Opción desconocida: $arg" >&2; exit 2 ;;
  esac
done

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
ok()   { printf '\033[32m✔ %s\033[0m\n' "$*"; }
fail() { printf '\033[31m✘ %s\033[0m\n' "$*" >&2; }
clean() { [[ -z "$(git -C "$1" status --porcelain)" ]] || { fail "Hay cambios sin guardar en $1:"; git -C "$1" status --short | head -20; exit 1; }; }

# Prueba dentro de la imagen $1 lo que digan los demás argumentos, en un contenedor desechable.
test_in() {
  local image="$1"; shift
  docker run --rm -e SUPER_OWNER_ID=1 -e DISCORD_TOKEN=dummy -e DISCORD_CLIENT_ID=1 -e DISCORD_CLIENT_SECRET=x \
    -v "$PROD":/src:ro -v "$DJ_DIR":/opt/dabot-dj:ro --entrypoint sh "$image" -c "
      mkdir -p /tmp/w && cd /src && tar --exclude=./.git --exclude=./data --exclude=./logs --exclude=./vault --exclude=./.env --exclude=./configs/[0-9]* --exclude=./cookies.txt -cf - . | tar -xf - -C /tmp/w
      cd /tmp/w && mkdir -p data logs && pip install -q pytest pytest-asyncio cryptography >/dev/null 2>&1
      python -m pytest -o addopts='' -q -p no:cacheprovider -W ignore $*" > "$LOG" 2>&1 \
    || { grep -aE '^(FAILED|ERROR|E  )|passed|failed' "$LOG" | tail -30; fail "Fallan las pruebas (detalle: $LOG)"; exit 1; }
  ok "pruebas: $(grep -aEo '[0-9]+ passed[^ ]*( [0-9]+ skipped)?' "$LOG" | tail -1)"
}

cd "$PROD"
COMMIT="$(git rev-parse --short HEAD)"
PREV="$(cut -d' ' -f1 .deployed-commit 2>/dev/null || true)"
git rev-parse -q --verify "${PREV:-x}^{commit}" >/dev/null 2>&1 || PREV="$COMMIT"
TS="$(date +%Y%m%d-%H%M%S)"

step "Comprobaciones"
clean "$PROD"
ok "todo guardado en git"
if [[ "$PREV" != "$COMMIT" ]] && ! git merge-base --is-ancestor "$PREV" HEAD; then
  fail "Lo que hay en marcha ($PREV) no está incluido en esta rama: se perderían cambios. Únelo antes."; exit 1
fi
ok "incluye todo lo que hay en marcha"

# ---------------------------------------------------------------------- DJ
if [[ $DO_DJ -eq 1 ]]; then
  clean "$DJ_DIR"
  step "Construyendo y probando la imagen de los DJ"
  docker build -q -t dabot-dj:candidata "$DJ_DIR" >/dev/null || { fail "No se construye"; exit 1; }
  test_in dabot-dj:candidata tests/test_voice_engine.py tests/test_dj_music_lab.py
  [[ $CHECK_ONLY -eq 1 ]] && { ok "Solo comprobaciones: todo bien"; exit 0; }
  docker tag dabot-dj:local dabot-dj:previous
  docker tag dabot-dj:candidata dabot-dj:local
  step "Reiniciando los DJ de uno en uno"
  for n in 1 2 3 4; do
    start="$(date +%s)"
    (cd "$DJ_DIR" && docker compose up -d --no-build --force-recreate "dj$n") >/dev/null 2>&1
    good=0
    for _ in $(seq 40); do
      out="$(docker logs --since "$start" "dabot-dj-$n" 2>&1 || true)"
      if grep -q 'Motor de voz listo' <<<"$out" && ! grep -q 'VOZ: ' <<<"$out" \
         && [[ "$(docker inspect -f '{{.State.Running}}' "dabot-dj-$n")" == "true" ]]; then good=1; break; fi
      sleep 2
    done
    if [[ $good -eq 0 ]]; then
      fail "dabot-dj-$n no arranca bien; vuelve la imagen anterior"
      docker tag dabot-dj:previous dabot-dj:local
      (cd "$DJ_DIR" && docker compose up -d --no-build --force-recreate)
      exit 1
    fi
    ok "dabot-dj-$n"
  done
  step "DJ en marcha ✔"
  exit 0
fi

# ---------------------------------------------------------------- bot y web
ruff check --no-cache --quiet . || { fail "ruff encontró errores"; exit 1; }
python3 scripts/check_js.py "$PROD" >/dev/null || { python3 scripts/check_js.py "$PROD"; fail "Hay errores de JavaScript"; exit 1; }
node scripts/check_handlers.js "$PROD" >/dev/null || { node scripts/check_handlers.js "$PROD"; fail "Hay botones sin código"; exit 1; }
ok "Python y JavaScript sin errores"

step "Construyendo y probando la imagen nueva"
docker build -q -t dabot-bot:candidata . >/dev/null || { fail "No se construye"; exit 1; }
if [[ $SKIP_TESTS -eq 1 ]]; then test_in dabot-bot:candidata tests/test_voice_engine.py; else test_in dabot-bot:candidata tests; fi
[[ $CHECK_ONLY -eq 1 ]] && { ok "Solo comprobaciones: todo bien ($COMMIT)"; exit 0; }

step "Copia de seguridad"
mkdir -p "$BACKUP_DIR"; chmod 700 "$BACKUP_DIR"
tar -C "$(dirname "$PROD")" -czf "$BACKUP_DIR/$TS.tgz" --exclude="$(basename "$PROD")/data" --exclude="$(basename "$PROD")/logs" \
  --exclude="$(basename "$PROD")/vault" --exclude='*/__pycache__' "$(basename "$PROD")"
python3 - "$PROD/data/dabot.db" "$BACKUP_DIR/$TS.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=30)
if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
    sys.exit("La base de datos no pasa integrity_check")
dst = sqlite3.connect(sys.argv[2]); src.backup(dst, pages=2000, sleep=0.01); dst.close()
PY
chmod 600 "$BACKUP_DIR/$TS".*
for ext in tgz db; do ls -1t "$BACKUP_DIR"/*."$ext" 2>/dev/null | tail -n +11 | xargs -r rm -f; done
docker tag dabot-bot:latest dabot-bot:previous
docker tag dabot-api:latest dabot-api:previous
ok "código y base de datos en $BACKUP_DIR/$TS.*"

SERVICES="bot api"; [[ $WEB -eq 1 ]] && SERVICES="api"
rollback() {
  fail "$1 — vuelvo a la versión anterior"
  if [[ "$PREV" != "$COMMIT" ]]; then git branch -f "fallido-$TS" HEAD; git reset -q --hard "$PREV"; fail "Lo que falló queda en la rama fallido-$TS"; fi
  docker tag dabot-bot:previous dabot-bot:latest
  docker tag dabot-api:previous dabot-api:latest
  docker compose up -d --no-build --force-recreate $SERVICES
  exit 1
}

step "Reiniciando: $SERVICES"
docker tag dabot-bot:candidata dabot-api:latest
[[ $WEB -eq 1 ]] || docker tag dabot-bot:candidata dabot-bot:latest
START="$(date +%s)"
docker compose up -d --no-build --force-recreate $SERVICES || rollback "No arranca"
ready() {
  local s
  for s in $SERVICES; do [[ "$(docker inspect -f '{{.State.Health.Status}}' "dabot-$s" 2>/dev/null)" == healthy ]] || return 1; done
  [[ $WEB -eq 1 ]] || docker logs --since "$START" dabot-bot 2>&1 | grep -q 'Logged in as'
}
until ready; do [[ $(date +%s) -gt $((START + HEALTH_TIMEOUT)) ]] && rollback "No quedó sano a tiempo"; sleep 3; done
PORT="$(grep -E '^PORT=' .env 2>/dev/null | cut -d= -f2 || true)"; PORT="${PORT:-8090}"
for path in /healthz / /static/js/dashboard/core.js /api/commands; do
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://127.0.0.1:$PORT$path")"
  [[ "$code" == 200 ]] || rollback "La web respondió $code en $path"
done
if [[ $WEB -eq 0 ]]; then
  LOGS="$(docker logs --since "$START" dabot-bot 2>&1)"
  ! grep -q 'Failed to load extension' <<<"$LOGS" || rollback "Hay módulos que no cargan"
  ! grep -q 'VOZ: ' <<<"$LOGS" || rollback "Con lo instalado no se oiría la música"
  grep -q 'Motor de voz listo' <<<"$LOGS" || rollback "El motor de voz no arrancó"
fi
for s in $SERVICES; do
  n="$(docker logs --since "$START" "dabot-$s" 2>&1 | grep -c Traceback || true)"
  [[ "$n" -eq 0 ]] || printf '\033[33m! %s errores en el arranque de dabot-%s: míralos\033[0m\n' "$n" "$s"
done
echo "$COMMIT $(date -Is)" > .deployed-commit
step "En marcha: $COMMIT ✔"
