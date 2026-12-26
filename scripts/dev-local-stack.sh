#!/usr/bin/env bash
# Local fixture stack without Docker: PostgreSQL 17, Temporal dev server, mock provider,
# worker and API, all on loopback. Usage: dev-local-stack.sh up|down|status|missing|studio [STATE_DIR]
# "missing" prints the parts that do not run, one on each line. service.sh keeps the stack running with it.
# Optional env: PG_BIN, PG_PORT (55432), TEMPORAL_PORT (7233), MOCK_PORT (8081), API_PORT (8000).
# It runs on macOS and Linux. What reads for meaning, speaks, listens and looks at pictures is built into a Mac only:
# elsewhere it has to be named, as below.
# Live research also needs RELEVANCE_JUDGE_COMMAND, and CLAIM_JUDGE_COMMAND to compare claims with other sources; when
# one is empty, up builds this Mac's own. With its own claim check it also reads articles, unless
# RESEARCH_READ_ARTICLES=0.
# Videos are made with this Mac's own tools, which up builds. Real footage and music come from the internet, so only
# with SALIENCE_DEV_LIVE_STUDIO=1. STUDIO_TOOLS names other tools instead, and STUDIO_TOOLS=none turns the studio off.
# "studio" builds and lists them, and starts nothing.
# Videos are posted to the owner's own page, http://127.0.0.1:$API_PORT/watch, which only this computer can open. Its
# folder is OWN_PAGE_DIR, or "page" in STATE_DIR. POSTING_PLACES names other places too, which need their own keys, and
# POSTING_PLACES=none turns posting off. What goes outside this computer always waits for a person's yes.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CMD="${1:-}"
STATE_DIR="${2:-$HOME/.local/share/salience/dev}"
case "$STATE_DIR" in
  /*) ;;
  *) STATE_DIR="$PWD/$STATE_DIR" ;;
esac

find_postgres() {  # folders: sets PG_BIN to the first that has PostgreSQL's programs, else to where PATH has them
  local folder
  for folder in "$@"; do
    if [ -x "$folder/initdb" ]; then PG_BIN="$folder"; return 0; fi
  done
  if folder="$(command -v initdb 2>/dev/null)"; then PG_BIN="${folder%/*}"; fi
}

# Homebrew on either kind of Mac, Debian and Ubuntu, Fedora and its relatives, Homebrew on Linux.
if [ -z "${PG_BIN:-}" ]; then
  PG_BIN=""
  find_postgres /opt/homebrew/opt/postgresql@17/bin /usr/local/opt/postgresql@17/bin /usr/lib/postgresql/17/bin \
    /usr/pgsql-17/bin /home/linuxbrew/.linuxbrew/opt/postgresql@17/bin
fi
PG_PORT="${PG_PORT:-55432}"
TEMPORAL_PORT="${TEMPORAL_PORT:-7233}"
MOCK_PORT="${MOCK_PORT:-8081}"
API_PORT="${API_PORT:-8000}"
PG_PASSWORD=salience
PY="${STACK_PYTHON:-$REPO/.venv/bin/python}"
PGDATA="$STATE_DIR/pgdata"
PIDS="$STATE_DIR/pids"
LOGS="$STATE_DIR/logs"
TOKEN_FILE="$STATE_DIR/token"
# The hosts the running worker may fetch research from, written when up starts it; empty when it is offline. A second
# line, "articles", when it also reads the pages that sources link to.
WORKER_RESEARCH="$STATE_DIR/worker-research"
# What the running worker makes videos with, written when up starts it: its STUDIO_TOOLS, its STUDIO_FILES_DIR, and why
# there are none. The API is given the same, and what it was given stands in the second file.
WORKER_STUDIO="$STATE_DIR/worker-studio"
API_STUDIO="$STATE_DIR/api-studio"
# Where the running API posts, written when up starts it: its POSTING_PLACES, OWN_PAGE_ADDRESS and OWN_PAGE_DIR,
# and "chosen" when somebody named that address. Any other follows the API's port.
API_PLACES="$STATE_DIR/api-places"
# Which models the owner connected, and their keys (content model). The worker and the API read it each time.
export MODEL_CONNECTIONS_DIR="${MODEL_CONNECTIONS_DIR:-$HOME/.local/share/salience/connections}"
DB_URL_BASE="postgresql+asyncpg://salience:$PG_PASSWORD@127.0.0.1:$PG_PORT"

if [ "$(uname -s)" = Darwin ]; then export LC_ALL=en_US.UTF-8; else export LC_ALL=C.UTF-8; fi  # which each has

usage() { echo "usage: $0 up|down|status|missing|studio [STATE_DIR]" >&2; exit 2; }

port_busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }  # bash's own, so it needs no other program

PROC=/proc

# A pid file holds the pid on line 1 and when it started on line 2. Files written by the previous version of this script
# hold only the pid.
proc_start() {  # pid: a text that no later process with this pid has
  if [ -r "$PROC/sys/kernel/random/boot_id" ]; then
    # Linux: ps works the time out from the clock there, so it can move by a second. The ticks since the start of the
    # computer do not. A name in brackets comes before them, and can have spaces and brackets of its own.
    [ -r "$PROC/$1/stat" ] || return 0
    echo "$(cat "$PROC/sys/kernel/random/boot_id") $(sed 's/.*) //' "$PROC/$1/stat" | cut -d ' ' -f 20)"
    return 0
  fi
  ps -o lstart= -p "$1" 2>/dev/null | sed 's/^ *//; s/ *$//'
}

component_exe() {  # name -> executable name expected on an old-format pid's command line
  case "$1" in
    temporal) echo temporal ;;
    mock | api) echo uvicorn ;;
    worker) echo dev_local_worker ;;
    postgres) echo postgres ;;
    *) return 1 ;;
  esac
}

owned_pid() {  # name -> prints the pid when the recorded process is alive and still the one we started
  local name="$1" file="$PIDS/$1.pid" pid recorded exe
  [ -f "$file" ] || return 1
  pid="$(sed -n 1p "$file")"
  recorded="$(sed -n 2p "$file")"
  case "$pid" in '' | *[!0-9]*) return 1 ;; esac
  kill -0 "$pid" 2>/dev/null || return 1
  if [ -n "$recorded" ]; then
    [ "$(proc_start "$pid")" = "$recorded" ] || return 1
  else
    exe="$(component_exe "$name")" || return 1
    ps -o command= -p "$pid" 2>/dev/null | grep -q -- "$exe" || return 1
  fi
  echo "$pid"
}

drop_stale() {  # name: forget a pid file whose process is gone or not ours; never signal it
  if [ -f "$PIDS/$1.pid" ] && ! owned_pid "$1" >/dev/null; then
    echo "$1: stale pid file (process gone or not ours); removed it and sent no signal"
    rm -f "$PIDS/$1.pid"
  fi
}

pg_running() { [ -f "$PGDATA/postmaster.pid" ] && "$PG_BIN/pg_isready" -q -h 127.0.0.1 -p "$PG_PORT"; }

pg_pid() {  # the pid that PostgreSQL left in its folder, when that is still PostgreSQL on this folder
  local pid
  pid="$(sed -n 1p "$PGDATA/postmaster.pid" 2>/dev/null)" || return 1
  case "$pid" in '' | *[!0-9]*) return 1 ;; esac
  ps -ww -o command= -p "$pid" 2>/dev/null | grep -qF -- "-D $PGDATA" || return 1
  echo "$pid"
}

drop_stale_postgres() {  # after a power cut the pid may be another program's, and PostgreSQL would not start for that
  if [ -f "$PGDATA/postmaster.pid" ] && ! pg_pid >/dev/null \
    && kill -0 "$(sed -n 1p "$PGDATA/postmaster.pid")" 2>/dev/null; then
    echo "postgres: stale pid file (now another program); removed it and sent no signal"
    rm -f "$PGDATA/postmaster.pid"
  fi
}

psql_as_salience() {  # psql args...
  PGPASSWORD="$PG_PASSWORD" "$PG_BIN/psql" -h 127.0.0.1 -p "$PG_PORT" -U salience "$@"
}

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
  local name="$1" pid
  shift
  # Added to, so that a restart keeps what the last one said, and service.sh can empty a file that is in use.
  nohup "$@" >>"$LOGS/$name.log" 2>&1 &
  pid=$!
  printf '%s\n%s\n' "$pid" "$(proc_start "$pid")" >"$PIDS/$name.pid"
}

stop_proc() {  # name: signal only a process this script started and that is still the same process
  local name="$1" pid i=0
  [ -f "$PIDS/$name.pid" ] || return 0
  if ! pid="$(owned_pid "$name")"; then
    drop_stale "$name"
    return 0
  fi
  kill "$pid" 2>/dev/null || true
  while owned_pid "$name" >/dev/null && [ "$i" -lt 15 ]; do sleep 1; i=$((i + 1)); done
  if owned_pid "$name" >/dev/null; then kill -9 "$pid" 2>/dev/null || true; fi
  echo "stopped $name"
  rm -f "$PIDS/$name.pid"
}

list_items() {  # value: its comma-separated items, trimmed, one per line; empty items left out
  printf '%s\n' "$1" | tr ',' '\n' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//' | grep -v '^$' || true
}

started_research_hosts() {  # the hosts a worker started now researches on, ", "-separated; nothing when offline
  # As the worker reads its settings: research is live only when a feed or search URL is set.
  [ -n "$(list_items "${RESEARCH_RSS_FEED_URLS:-},${RESEARCH_RSS_SEARCH_URLS:-}")" ] || return 0
  list_items "${RESEARCH_ALLOWED_DOMAINS:-}" | paste -s -d , - | sed 's/,/, /g'
}

reads_articles() {  # whether a worker started now reads the articles that sources link to
  case "$(printf '%s' "${RESEARCH_READ_ARTICLES:-}" | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')" in
    1 | true | yes) [ -n "${CLAIM_JUDGE_COMMAND:-}" ] || model_for_checks ;;
    *) return 1 ;;
  esac
}

reading_line() {  # on|off
  if [ "$1" = on ]; then
    echo "reading articles: on (the public pages that sources link to)"
  else
    echo "reading articles: off"
  fi
}

research_line() {  # what the running worker researches on, as recorded when up started it
  local hosts
  if [ ! -f "$WORKER_RESEARCH" ]; then
    echo "live research: unknown"
  elif hosts="$(sed -n 1p "$WORKER_RESEARCH")" && [ -n "$hosts" ]; then
    echo "live research: on ($hosts)"
    if [ "$(sed -n 2p "$WORKER_RESEARCH")" = articles ]; then reading_line on; else reading_line off; fi
  else
    echo "live research: off"
  fi
}

model_for_checks() {  # whether the owner chose a model that can do the checks
  grep -Eq '"(model|checks)": *"' "$MODEL_CONNECTIONS_DIR/connections.json" 2>/dev/null
}

prepare_check() {  # what variable tool: have a program that can do this check, and name it in the variable
  local what="$1" variable="$2" tool="$3" source="$REPO/tools/$3/main.swift" built="" new answer ready=1
  local judge="${!variable:-}" name given=()
  if [ -z "$judge" ]; then
    judge="$STATE_DIR/bin/$tool"
    built="$judge"
    # The source it was built from is kept beside it: checkouts share this folder, and file times cannot tell them apart.
    if ! [ -f "$judge" ] || ! cmp -s "$source" "$judge.swift"; then
      if ! program_there swiftc; then
        if model_for_checks; then
          echo "$what: the connected model"
          return 0
        fi
        echo "nothing here can do the $what, so live research cannot start; connect a model (content model use) or name a program in $variable" >&2
        exit 1
      fi
      new="$judge.new.$$"
      mkdir -p "$STATE_DIR/bin"
      cp "$source" "$new.swift"
      if ! swiftc "$new.swift" -o "$new" >"$LOGS/$tool.log" 2>&1; then
        rm -f "$new" "$new.swift"
        echo "the $what could not be built, so live research cannot start; see $LOGS/$tool.log" >&2
        exit 1
      fi
      mv "$new" "$judge"
      mv "$new.swift" "$judge.swift"
    fi
  elif [ "${judge#/}" = "$judge" ] || ! [ -f "$judge" ] || ! [ -x "$judge" ]; then
    echo "$variable must be an absolute path to an executable file" >&2
    exit 1
  fi
  # Checked with only the variables the worker will give it (salience/programs.py), so that a missing key shows.
  for name in HOME PATH TMPDIR LANG; do
    if [ -n "${!name+set}" ]; then given+=("$name=${!name}"); fi
  done
  answer="$(env -i "${given[@]}" "$judge" --check 2>&1 </dev/null)" || ready=0
  answer="${answer%%$'\n'*}"
  if [ -z "${answer//[[:space:]]/}" ]; then
    ready=0
    answer="it gave no answer"
  fi
  if [ "$ready" = 0 ]; then
    if [ -n "$built" ]; then rm -f "$built" "$built.swift"; fi  # In case it is the file that is broken.
    echo "the $what cannot run here, so live research cannot start: $answer" >&2
    exit 1
  fi
  export "$variable=$judge"
  echo "$what: $judge"
}

prepare_checks() {  # live research only: what checks that sources are about the topic, and compares their claims
  if [ "${SALIENCE_DEV_LIVE_RESEARCH:-}" != 1 ] \
    || [ -z "$(list_items "${RESEARCH_RSS_FEED_URLS:-},${RESEARCH_RSS_SEARCH_URLS:-}")" ]; then
    return 0
  fi
  prepare_check "topic check" RELEVANCE_JUDGE_COMMAND relevance-judge
  if [ -z "${CLAIM_JUDGE_COMMAND:-}" ] && ! program_there swiftc && ! model_for_checks; then
    # Research works without it, so a machine that cannot build it is not kept from research.
    echo "claim check: none, so a person has to check every claim"
  else
    if [ -z "${CLAIM_JUDGE_COMMAND:-}" ]; then export RESEARCH_READ_ARTICLES="${RESEARCH_READ_ARTICLES:-1}"; fi
    prepare_check "claim check" CLAIM_JUDGE_COMMAND claim-judge
  fi
  if reads_articles; then reading_line on; else reading_line off; fi
}

program_there() {  # name-or-path: whether it can be run
  command -v "$1" >/dev/null 2>&1
}

no_studio() {  # why
  # Without tools the folder is of no use, and one that is not a full path would stop the worker all the same.
  export STUDIO_TOOLS="" STUDIO_FILES_DIR=""
  STUDIO_WHY_NOT="$1"
}

build_mac_tools() {  # sets MAC_TOOLS to the folder with the tools of this very source, and builds them if need be
  # The folder is named by its source, so another checkout never replaces what a running worker uses. Nothing here is
  # deleted for the same reason.
  local from="$REPO/tools/studio-mac" name new
  name="$(cat "$from/build.sh" "$from"/*.swift | openssl dgst -sha256 | sed 's/.* //' | cut -c1-16)"
  MAC_TOOLS="$STATE_DIR/bin/studio-$name"
  if [ -d "$MAC_TOOLS" ]; then return 0; fi
  mkdir -p "$STATE_DIR/bin" "$LOGS"
  new="new.$$"
  if ! bash "$from/build.sh" "$STATE_DIR/bin/$new" >"$LOGS/studio-mac.log" 2>&1; then
    rm -rf "$STATE_DIR/bin/$new"
    return 1
  fi
  # Not with mv, which would put it inside the folder of another up that was first by a hair.
  if ! "$PY" -c 'import os, sys; os.rename(*sys.argv[1:])' "$STATE_DIR/bin/$new" "$MAC_TOOLS" 2>/dev/null; then
    rm -rf "$STATE_DIR/bin/$new"
    [ -d "$MAC_TOOLS" ]
  fi
}

prepare_studio() {  # what a worker started now makes videos with; without it the stack does all the rest
  local tool said MAC_TOOLS=""
  STUDIO_WHY_NOT=""
  export STUDIO_FILES_DIR="${STUDIO_FILES_DIR:-$STATE_DIR/studio}"
  export STUDIO_PICTURES_DIR="${STUDIO_PICTURES_DIR:-$STATE_DIR/pictures}"
  case "${SALIENCE_DEV_LIVE_STUDIO:-0}" in
    0 | 1) ;;
    *)
      # The worker refuses such a flag, and all the rest of the stack should not have to do without a worker.
      export SALIENCE_DEV_LIVE_STUDIO=0
      no_studio "SALIENCE_DEV_LIVE_STUDIO must be unset, '0' or '1'"
      return 0
      ;;
  esac
  if [ "$(list_items "${STUDIO_TOOLS:-}")" = none ]; then
    no_studio "STUDIO_TOOLS is none"
    return 0
  fi
  if ! program_there "${STUDIO_FFMPEG:-ffmpeg}" || ! program_there "${STUDIO_FFPROBE:-ffprobe}"; then
    no_studio "FFmpeg or FFprobe was not found"
    return 0
  fi
  if [ -z "$(list_items "${STUDIO_TOOLS:-}")" ]; then
    if [ "$(uname -s)" != Darwin ]; then
      if [ "${SALIENCE_DEV_LIVE_STUDIO:-}" != 1 ]; then
        no_studio "this system has no tools of its own; set SALIENCE_DEV_LIVE_STUDIO=1 to use the connected model and real footage, or name tools in STUDIO_TOOLS"
        return 0
      fi
    elif ! program_there swiftc; then
      no_studio "the Mac's tools cannot be built here"
      return 0
    elif ! build_mac_tools; then
      no_studio "the Mac's tools could not be built; see $LOGS/studio-mac.log"
      return 0
    fi
    STUDIO_TOOLS=""
    # First, so that a model that the owner connected comes before the Mac's own. Without one they say so and are passed.
    # Artists that cost money are there once they are connected, and are only asked for a video that may cost something.
    if [ "${SALIENCE_DEV_LIVE_STUDIO:-}" = 1 ]; then STUDIO_TOOLS="connected-writer,connected-eye,connected-artists"; fi
    if [ -n "${MAC_TOOLS:-}" ]; then
      for tool in voice eye ear writer titles graphic music; do STUDIO_TOOLS="$STUDIO_TOOLS,$MAC_TOOLS/mac-$tool"; done
    else
      STUDIO_TOOLS="$STUDIO_TOOLS,drawn-titles,drawn-graphic"
    fi
    # The scenes that somebody chooses for a shot, and lettering that moves, where there is a browser to draw them.
    if [ -n "${STUDIO_BROWSER:-}" ] || [ -x "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ] \
      || program_there google-chrome || program_there chromium || program_there chromium-browser; then
      STUDIO_TOOLS="$STUDIO_TOOLS,three-scene,moving-titles"
    fi
    if [ "${SALIENCE_DEV_LIVE_STUDIO:-}" = 1 ]; then
      STUDIO_TOOLS="$STUDIO_TOOLS,wikimedia-footage,nasa-footage,free-pictures,wikimedia-music"
    fi
    export STUDIO_TOOLS="${STUDIO_TOOLS#,}"
  fi
  # Opened here as the worker will open them, since a worker whose tools cannot be opened does not start.
  if ! said="$(PYTHONPATH="$REPO/src" "$PY" "$REPO/scripts/dev_local_worker.py" --check-studio 2>/dev/null)"; then
    no_studio "${said:-the tools could not be opened}"
  fi
}

studio_line() {  # tools [why there are none]
  local tools
  tools="$(list_items "$1" | sed 's|.*/||' | paste -s -d , - | sed 's/,/, /g')"
  if [ -z "$tools" ]; then
    echo "studio: none, so no videos are made${2:+ ($2)}"
    return 0
  fi
  echo "studio: $tools"
  if [ -z "$(list_items "$1" | sed 's|.*/||' | grep -v -e '^mac-' -e '^drawn-' -e '^three-scene$' -e '^moving-titles$' || true)" ]; then
    echo "studio: no footage and no pictures, so every shot is a graphic; set SALIENCE_DEV_LIVE_STUDIO=1 to let it fetch real ones"
  fi
}

running_studio_line() {  # what the running worker makes videos with, as recorded when up started it
  if [ -f "$WORKER_STUDIO" ]; then
    studio_line "$(sed -n 1p "$WORKER_STUDIO")" "$(sed -n 3p "$WORKER_STUDIO")"
  else
    echo "studio: unknown"
  fi
}

posts_at() {  # line of the record: what the API that up started last has there; nothing after down
  sed -n "$1p" "$API_PLACES" 2>/dev/null || true
}

check_places() {  # a wrong name, folder or address is told before anything starts, since the API would refuse to
  # What this shell does not name stays as it was, also when the API has to be started again for another reason.
  local address folder
  address=""
  if [ "$(posts_at 4)" = chosen ]; then address="$(posts_at 2)"; fi
  PAGE_ADDRESS_IS=""
  if [ -n "${OWN_PAGE_ADDRESS:-$address}" ]; then PAGE_ADDRESS_IS=chosen; fi
  folder="$(posts_at 3)"
  POSTING_PLACES="${POSTING_PLACES:-$(posts_at 1)}"
  export POSTING_PLACES="${POSTING_PLACES:-own-page}"
  export OWN_PAGE_DIR="${OWN_PAGE_DIR:-${folder:-$STATE_DIR/page}}"
  export OWN_PAGE_ADDRESS="${OWN_PAGE_ADDRESS:-${address:-http://127.0.0.1:$API_PORT}}"
  case "$OWN_PAGE_DIR" in /*) ;; *) echo "OWN_PAGE_DIR must be an absolute path" >&2; exit 1 ;; esac
  case "$OWN_PAGE_ADDRESS" in
    http://* | https://*) ;;
    *) echo "OWN_PAGE_ADDRESS must begin with http:// or https://" >&2; exit 1 ;;
  esac
  # These two need nothing more. Any other name is looked up as the API will.
  case "$POSTING_PLACES" in own-page | none) return 0 ;; esac
  PYTHONPATH="$REPO/src" "$PY" -c '
import os, sys
from salience.config import ConfigurationError, Settings
from salience.posting.runtime import open_places
try:
    open_places(Settings.for_worker(), os.environ)
except ConfigurationError as error:
    sys.exit(str(error))
' || exit 1
}

places_line() {  # where the running API posts, as recorded when up started it
  local places outside inside='^own-page$'
  if [ ! -f "$API_PLACES" ]; then
    echo "posting: unknown"
    return 0
  fi
  places="$(list_items "$(sed -n 1p "$API_PLACES")" | paste -s -d , - | sed 's/,/, /g')"
  if [ -z "$places" ] || [ "$places" = none ]; then
    echo "posting: none, so finished videos stay in the studio"
    return 0
  fi
  # A page at another address than this computer's is outside too, as salience/posting/places/own_page.py has it.
  case "$(posts_at 2)/" in
    http://127.0.0.1[:/]* | http://localhost[:/]* | "http://[::1]"[:/]*) ;;
    https://127.0.0.1[:/]* | https://localhost[:/]* | "https://[::1]"[:/]*) ;;
    *) inside='^$' ;;
  esac
  outside="$(list_items "$places" | grep -v "$inside" | paste -s -d , - | sed 's/,/, /g' || true)"
  echo "posting: $places ($(sed -n 2p "$API_PLACES")/watch)${outside:+; outside this computer: $outside}"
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

api_up() {
  # The API shows what the worker makes, so it has the worker's tools and folder and not those of this shell.
  if owned_pid api >/dev/null && [ -f "$WORKER_STUDIO" ] \
    && [ "$(sed -n 1,2p "$WORKER_STUDIO")" != "$(sed -n 1,2p "$API_STUDIO" 2>/dev/null)" ]; then
    echo "the api had another studio than the worker, so it is started again"
    stop_proc api
  fi
  if owned_pid api >/dev/null; then
    echo "api already running"
    return 0
  fi
  drop_stale api
  refuse_if_foreign api "$API_PORT"
  export STUDIO_TOOLS="" STUDIO_FILES_DIR=""
  if [ -f "$WORKER_STUDIO" ]; then
    STUDIO_TOOLS="$(sed -n 1p "$WORKER_STUDIO")"
    STUDIO_FILES_DIR="$(sed -n 2p "$WORKER_STUDIO")"
  fi
  if [ -f "$API_PLACES" ] && [ "$(posts_at 1)" != "${POSTING_PLACES:-none}" ]; then
    echo "the api posts to other places now: ${POSTING_PLACES:-none} (before: $(posts_at 1))"
  fi
  printf '%s\n' "${POSTING_PLACES:-none}" "${OWN_PAGE_ADDRESS:-}" "${OWN_PAGE_DIR:-}" "${PAGE_ADDRESS_IS:-}" \
    >"$API_PLACES"
  app_env start_proc api "$PY" -m uvicorn salience.api.app:create_configured_app --factory \
    --host 127.0.0.1 --port "$API_PORT" --no-access-log
  printf '%s\n' "$STUDIO_TOOLS" "$STUDIO_FILES_DIR" >"$API_STUDIO"
  wait_for api 60 curl -fsS "http://127.0.0.1:$API_PORT/health/ready"
  echo "api ready on $API_PORT"
}

up() {
  mkdir -p "$STATE_DIR" "$PIDS" "$LOGS"
  chmod 700 "$STATE_DIR"
  if [ ! -f "$TOKEN_FILE" ]; then
    (umask 077; openssl rand -hex 24 >"$TOKEN_FILE")
  fi
  chmod 600 "$TOKEN_FILE"

  if owned_pid api >/dev/null && [ -n "${POSTING_PLACES:-}" ] && [ "$POSTING_PLACES" != "$(posts_at 1)" ]; then
    echo "api already running; it keeps its places to post until it is started again"
  fi
  check_places
  # Before anything starts, so a refusal leaves nothing running. A running worker keeps the one it has.
  if ! owned_pid worker >/dev/null; then prepare_checks; fi

  # PostgreSQL
  if pg_running; then
    echo "postgres already running"
  else
    drop_stale_postgres
    refuse_if_foreign postgres "$PG_PORT"
    if ! [ -x "$PG_BIN/initdb" ]; then
      echo "PostgreSQL 17 was not found; install it, or set PG_BIN to the folder with its programs" >&2
      exit 1
    fi
    if [ ! -f "$PGDATA/PG_VERSION" ]; then
      local pwfile
      pwfile="$(mktemp "$STATE_DIR/pwfile.XXXXXX")"
      printf '%s\n' "$PG_PASSWORD" >"$pwfile"
      if ! "$PG_BIN/initdb" -D "$PGDATA" -U salience --auth=scram-sha-256 --pwfile="$pwfile" -E UTF8 \
        >"$LOGS/initdb.log" 2>&1; then
        rm -f "$pwfile"
        echo "initdb failed; see $LOGS/initdb.log" >&2
        exit 1
      fi
      rm -f "$pwfile"
    fi
    "$PG_BIN/pg_ctl" -D "$PGDATA" -l "$LOGS/postgres.log" -w \
      -o "-p $PG_PORT -c listen_addresses=127.0.0.1 -c unix_socket_directories=''" start >/dev/null
    wait_for postgres 30 "$PG_BIN/pg_isready" -h 127.0.0.1 -p "$PG_PORT"
  fi
  # Password auth on loopback. A data directory from an older run (trust auth) also accepts this.
  if ! psql_as_salience -d postgres -qAt -c "SELECT 1" >/dev/null; then
    echo "cannot connect to postgres on $PG_PORT as salience with the password" >&2
    exit 1
  fi
  local db
  for db in salience salience_test; do
    if [ "$(psql_as_salience -d postgres -qAt -c "SELECT 1 FROM pg_database WHERE datname='$db'")" != "1" ]; then
      psql_as_salience -d postgres -qAt -c "CREATE DATABASE $db OWNER salience" >/dev/null
    fi
    (cd "$REPO" && DATABASE_URL="$DB_URL_BASE/$db" PYTHONPATH="$REPO/src" "$PY" -m alembic upgrade head) \
      >>"$LOGS/migrate.log" 2>&1
  done
  echo "postgres ready on $PG_PORT, databases migrated"

  # Temporal
  if owned_pid temporal >/dev/null; then
    echo "temporal already running"
  else
    drop_stale temporal
    refuse_if_foreign temporal "$TEMPORAL_PORT"
    start_proc temporal temporal server start-dev --ip 127.0.0.1 --port "$TEMPORAL_PORT" \
      --headless --db-filename "$STATE_DIR/temporal.db"
    wait_for temporal 60 port_busy "$TEMPORAL_PORT"
    echo "temporal ready on $TEMPORAL_PORT"
  fi

  # Mock provider
  if owned_pid mock >/dev/null; then
    echo "mock provider already running"
  else
    drop_stale mock
    refuse_if_foreign "mock provider" "$MOCK_PORT"
    PYTHONPATH="$REPO/src" start_proc mock "$PY" -m uvicorn salience.fixtures.mock_effect_provider:app \
      --host 127.0.0.1 --port "$MOCK_PORT"
    wait_for "mock provider" 30 port_busy "$MOCK_PORT"
    echo "mock provider ready on $MOCK_PORT"
  fi

  # Worker
  local search_only=""
  if owned_pid worker >/dev/null; then
    echo "worker already running"
    if [ "${SALIENCE_DEV_LIVE_RESEARCH:-}" = 1 ]; then
      echo "worker already running; it keeps its research settings until down"
    fi
    if [ -n "${SALIENCE_DEV_LIVE_STUDIO:-}${STUDIO_TOOLS:-}" ]; then
      echo "worker already running; it keeps its studio until down"
    fi
  else
    drop_stale worker
    rm -f "$WORKER_RESEARCH" "$WORKER_STUDIO"
    # Built here and not before PostgreSQL: it can take a minute, and the stack is of use without it.
    prepare_studio
    app_env start_proc worker "$PY" "$REPO/scripts/dev_local_worker.py"
    sleep 3
    if ! owned_pid worker >/dev/null; then
      echo "worker exited at startup; see $LOGS/worker.log" >&2
      exit 1
    fi
    printf '%s\n' "$STUDIO_TOOLS" "$STUDIO_FILES_DIR" "$STUDIO_WHY_NOT" >"$WORKER_STUDIO"
    started_research_hosts >"$WORKER_RESEARCH"
    if [ -s "$WORKER_RESEARCH" ] && reads_articles; then echo articles >>"$WORKER_RESEARCH"; fi
    if [ -s "$WORKER_RESEARCH" ] && [ -z "$(list_items "${RESEARCH_RSS_FEED_URLS:-}")" ]; then
      search_only=1
    fi
    echo "worker started"
  fi

  # API
  api_up
  research_line
  if [ -n "$search_only" ]; then
    echo "live research: search only; goals without a video intent need a fixed feed"
  fi
  running_studio_line
  places_line
  echo "token file: $TOKEN_FILE"
  echo "the page: CONTROL_PLANE_TOKEN=\$(cat '$TOKEN_FILE') SALIENCE_CONTROL_URL=http://127.0.0.1:$API_PORT content base open"
}

down() {
  stop_proc api
  stop_proc worker
  rm -f "$WORKER_RESEARCH" "$WORKER_STUDIO" "$API_STUDIO" "$API_PLACES"
  stop_proc mock
  stop_proc temporal
  if pg_pid >/dev/null; then
    "$PG_BIN/pg_ctl" -D "$PGDATA" -m fast -w stop >/dev/null 2>&1 || true
    echo "stopped postgres"
  fi
}

status() {
  local name
  if pg_running; then echo "postgres: running"; else echo "postgres: stopped"; fi
  for name in temporal mock worker api; do
    if owned_pid "$name" >/dev/null; then
      echo "$name: running"
    elif [ -f "$PIDS/$name.pid" ]; then
      echo "$name: stale pid file (process gone or not ours)"
    else
      echo "$name: stopped"
    fi
  done
  if owned_pid worker >/dev/null; then
    research_line
    running_studio_line
  fi
  if owned_pid api >/dev/null; then places_line; fi
}

missing() {
  local name
  pg_running || echo postgres
  for name in temporal mock worker api; do
    owned_pid "$name" >/dev/null || echo "$name"
  done
}

case "$CMD" in
  up) up ;;
  down) down ;;
  status) status ;;
  missing) missing ;;
  studio)
    prepare_studio
    studio_line "$STUDIO_TOOLS" "$STUDIO_WHY_NOT"
    ;;
  functions) ;;  # for tests, which read this file and call its functions
  *) usage ;;
esac
