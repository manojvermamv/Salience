#!/usr/bin/env bash
# Local fixture stack without Docker: PostgreSQL 17, Temporal dev server, mock provider,
# worker and API, all on loopback. Usage: dev-local-stack.sh up|down|status [STATE_DIR]
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CMD="${1:-}"
STATE_DIR="${2:-$HOME/.local/share/salience/dev}"
PG_BIN=/opt/homebrew/opt/postgresql@17/bin
PG_PORT=55432
TEMPORAL_PORT=7233
MOCK_PORT=8081
API_PORT=8000
PY="$REPO/.venv/bin/python"
PGDATA="$STATE_DIR/pgdata"
PIDS="$STATE_DIR/pids"
LOGS="$STATE_DIR/logs"
TOKEN_FILE="$STATE_DIR/token"
DB_URL_BASE="postgresql+asyncpg://salience:salience@127.0.0.1:$PG_PORT"

export LC_ALL=en_US.UTF-8

usage() { echo "usage: $0 up|down|status [STATE_DIR]" >&2; exit 2; }

port_busy() { lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }

pid_alive() {  # pid file path
  [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null
}

pg_running() { [ -f "$PGDATA/postmaster.pid" ] && "$PG_BIN/pg_isready" -q -h 127.0.0.1 -p "$PG_PORT"; }

refuse_if_foreign() {  # name port
  if port_busy "$2"; then
    echo "port $2 ($1) is already in use by a process this script did not start" >&2
    exit 1
  fi
}

wait_for() {  # description timeout_seconds command...
  local what="$1" limit="$2" i=0
  shift 2
  until "$@" >/dev/null 2>&1; do
    i=$((i + 1))
    if [ "$i" -ge "$limit" ]; then
      echo "timed out waiting for $what (see $LOGS)" >&2
      exit 1
    fi
    sleep 1
  done
}

start_proc() {  # name command...
  local name="$1"
  shift
  nohup "$@" >"$LOGS/$name.log" 2>&1 &
  echo $! >"$PIDS/$name.pid"
}

stop_proc() {
  local name="$1" pidfile="$PIDS/$1.pid" i=0
  if pid_alive "$pidfile"; then
    kill "$(cat "$pidfile")" 2>/dev/null || true
    while pid_alive "$pidfile" && [ "$i" -lt 15 ]; do sleep 1; i=$((i + 1)); done
    pid_alive "$pidfile" && kill -9 "$(cat "$pidfile")" 2>/dev/null || true
    echo "stopped $name"
  fi
  rm -f "$pidfile"
}

app_env() {
  DATABASE_URL="$DB_URL_BASE/salience" \
  TEMPORAL_TARGET="127.0.0.1:$TEMPORAL_PORT" \
  WORKER_TASK_QUEUE=salience-local \
  MOCK_EFFECT_PROVIDER_URL="http://127.0.0.1:$MOCK_PORT" \
  OBJECT_STORE_ENDPOINT=http://127.0.0.1:3900 \
  CONTROL_PLANE_TOKEN="$(cat "$TOKEN_FILE")" \
  SALIENCE_DEPLOYMENT_MODE=fixture \
  PYTHONPATH="$REPO/src" \
  "$@"
}

up() {
  mkdir -p "$PIDS" "$LOGS"
  if [ ! -f "$TOKEN_FILE" ]; then
    (umask 077; openssl rand -hex 24 >"$TOKEN_FILE")
  fi
  chmod 600 "$TOKEN_FILE"

  # PostgreSQL
  if pg_running; then
    echo "postgres already running"
  else
    refuse_if_foreign postgres "$PG_PORT"
    if [ ! -f "$PGDATA/PG_VERSION" ]; then
      "$PG_BIN/initdb" -D "$PGDATA" -U salience --auth=trust -E UTF8 >"$LOGS/initdb.log" 2>&1
    fi
    "$PG_BIN/pg_ctl" -D "$PGDATA" -l "$LOGS/postgres.log" -w \
      -o "-p $PG_PORT -c listen_addresses=127.0.0.1 -c unix_socket_directories=''" start >/dev/null
    wait_for postgres 30 "$PG_BIN/pg_isready" -h 127.0.0.1 -p "$PG_PORT"
  fi
  local psql=("$PG_BIN/psql" -h 127.0.0.1 -p "$PG_PORT" -U salience -d postgres -qAt)
  "${psql[@]}" -c "ALTER USER salience PASSWORD 'salience'" >/dev/null
  local db
  for db in salience salience_test; do
    if [ "$("${psql[@]}" -c "SELECT 1 FROM pg_database WHERE datname='$db'")" != "1" ]; then
      "${psql[@]}" -c "CREATE DATABASE $db OWNER salience" >/dev/null
    fi
    (cd "$REPO" && DATABASE_URL="$DB_URL_BASE/$db" PYTHONPATH="$REPO/src" "$PY" -m alembic upgrade head) \
      >>"$LOGS/migrate.log" 2>&1
  done
  echo "postgres ready on $PG_PORT, databases migrated"

  # Temporal
  if pid_alive "$PIDS/temporal.pid"; then
    echo "temporal already running"
  else
    refuse_if_foreign temporal "$TEMPORAL_PORT"
    start_proc temporal temporal server start-dev --ip 127.0.0.1 --port "$TEMPORAL_PORT" \
      --headless --db-filename "$STATE_DIR/temporal.db"
    wait_for temporal 60 nc -z 127.0.0.1 "$TEMPORAL_PORT"
    echo "temporal ready on $TEMPORAL_PORT"
  fi

  # Mock provider
  if pid_alive "$PIDS/mock.pid"; then
    echo "mock provider already running"
  else
    refuse_if_foreign "mock provider" "$MOCK_PORT"
    PYTHONPATH="$REPO/src" start_proc mock "$PY" -m uvicorn salience.fixtures.mock_effect_provider:app \
      --host 127.0.0.1 --port "$MOCK_PORT"
    wait_for "mock provider" 30 nc -z 127.0.0.1 "$MOCK_PORT"
    echo "mock provider ready on $MOCK_PORT"
  fi

  # Worker
  if pid_alive "$PIDS/worker.pid"; then
    echo "worker already running"
  else
    app_env start_proc worker "$PY" "$REPO/scripts/dev_local_worker.py"
    sleep 3
    if ! pid_alive "$PIDS/worker.pid"; then
      echo "worker exited at startup; see $LOGS/worker.log" >&2
      exit 1
    fi
    echo "worker started"
  fi

  # API
  if pid_alive "$PIDS/api.pid"; then
    echo "api already running"
  else
    refuse_if_foreign api "$API_PORT"
    app_env start_proc api "$PY" -m uvicorn salience.api.app:create_configured_app --factory \
      --host 127.0.0.1 --port "$API_PORT"
    wait_for api 60 curl -fsS "http://127.0.0.1:$API_PORT/health/ready"
    echo "api ready on $API_PORT"
  fi
  echo "token file: $TOKEN_FILE"
}

down() {
  stop_proc api
  stop_proc worker
  stop_proc mock
  stop_proc temporal
  if [ -f "$PGDATA/postmaster.pid" ]; then
    "$PG_BIN/pg_ctl" -D "$PGDATA" -m fast -w stop >/dev/null 2>&1 || true
    echo "stopped postgres"
  fi
}

status() {
  local name
  if pg_running; then echo "postgres: running"; else echo "postgres: stopped"; fi
  for name in temporal mock worker api; do
    if pid_alive "$PIDS/$name.pid"; then echo "$name: running"; else echo "$name: stopped"; fi
  done
}

case "$CMD" in
  up) up ;;
  down) down ;;
  status) status ;;
  *) usage ;;
esac
