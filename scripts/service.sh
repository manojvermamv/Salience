#!/usr/bin/env bash
# Keeps the local stack (dev-local-stack.sh) running on this computer, also after a login: with launchd on a Mac, with
# systemd on Linux, and with "run" under anything else. See docs/guide/always-on.md.
# Usage: service.sh save-settings | install | uninstall | status | run | print-service | backup [DIR] | restore-test [DIR]
# Optional env: SERVICE_STATE_DIR (the stack's state folder). For tests: SERVICE_STACK, SERVICE_EVERY, SERVICE_LOG_LIMIT.
set -euo pipefail

SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/service.sh"
SERVICE_DIR="${SERVICE_STATE_DIR:-$HOME/.local/share/salience/dev}"
STACK="${SERVICE_STACK:-${SELF%/*}/dev-local-stack.sh}"
CODE="${SELF%/scripts/*}"
APP="$SERVICE_DIR/app"  # the copy of the code that the service runs; install makes it
RUNS="$APP/scripts/service.sh"
SETTINGS_FILE="$SERVICE_DIR/settings"
BACKUPS="$SERVICE_DIR/backups"
SYSTEM="$(uname -s)"
LABEL=local.salience.stack
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
UNIT=salience-stack.service
UNIT_FILE="$HOME/.config/systemd/user/$UNIT"  # not from XDG_CONFIG_HOME, which systemd itself may not have been given
EVERY="${SERVICE_EVERY:-30}"  # seconds between two looks at the stack; the pauses are counted in it
LOG_LIMIT="${SERVICE_LOG_LIMIT:-20971520}"
LOW_GB=8
KEEP_BACKUPS=7

# All that is ever saved. No keys, tokens or passwords: a tool or place that needs one cannot get it from here.
SETTINGS="PG_BIN PG_PORT TEMPORAL_PORT MOCK_PORT API_PORT
SALIENCE_DEV_LIVE_RESEARCH RESEARCH_RSS_FEED_URLS RESEARCH_RSS_SEARCH_URLS RESEARCH_ALLOWED_DOMAINS
RESEARCH_READ_ARTICLES RELEVANCE_JUDGE_COMMAND CLAIM_JUDGE_COMMAND MODEL_CONNECTIONS_DIR
SALIENCE_DEV_LIVE_STUDIO STUDIO_TOOLS STUDIO_FILES_DIR STUDIO_PICTURES_DIR STUDIO_FFMPEG STUDIO_FFPROBE STUDIO_BROWSER
POSTING_PLACES OWN_PAGE_DIR OWN_PAGE_ADDRESS"
LOADED=""

fail() { echo "$1" >&2; exit 1; }

by_hand() { fail "$1. Let what starts programs here run this, as the user that owns the stack: $SELF run"; }

size_of() { wc -c <"$1" | tr -d ' '; }

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $1"; }

# --- Settings

refusal() {  # name value: why this may not be kept; nothing when it may
  case "$1" in
    *TOKEN* | *SECRET* | *PASS* | *KEY* | *CREDENTIAL* | *AUTH* | *COOKIE*) echo "looks like a secret"; return 0 ;;
  esac
  if ! printf '%s\n' $SETTINGS | grep -qxF -- "$1"; then echo "is not one of the settings that are kept"; return 0; fi
  case "$2" in *[[:cntrl:]]*) echo "has a line break or another control character"; return 0 ;; esac
  if printf '%s' "$2" | grep -Eiq '://[^/?#]*@'; then echo "has a user or password in an address"; return 0; fi
  if printf '%s' "$2" | grep -Eiq \
    '[?&#;]([^=&#]*(key|token|secret|pass|pwd|auth|cred|session)[^=&#]*|([^=&#]*[-_.])?sig(nature)?)='; then
    echo "has what looks like a key in an address"
  fi
}

save_settings() {  # what this shell sets replaces what was saved, and an empty value takes it away
  local name value why new
  umask 077
  mkdir -p "$SERVICE_DIR"
  new="$(mktemp "$SETTINGS_FILE.XXXXXX")"
  trap 'rm -f "$new"' EXIT
  for name in $SETTINGS; do
    if [ -n "${!name+set}" ]; then
      value="${!name}"
    else
      value="$(sed -n "s/^$name=//p" "$SETTINGS_FILE" 2>/dev/null | tail -1)" || value=""
    fi
    [ -n "$value" ] || continue
    why="$(refusal "$name" "$value")"
    [ -z "$why" ] || fail "$name $why, so nothing was saved"
    printf '%s=%s\n' "$name" "$value" >>"$new"
  done
  mv "$new" "$SETTINGS_FILE"
  trap - EXIT
  echo "saved in $SETTINGS_FILE (a service that runs takes them after another install):"
  cat "$SETTINGS_FILE"
  if sed -n 's/^POSTING_PLACES=//p' "$SETTINGS_FILE" | tr ',' '\n' | tr -d ' ' | grep -qvx -e own-page -e none -e ''; then
    echo "note: places other than own-page need their own keys, which are never saved here. Without them the stack" \
      "does not start, so the service cannot use them." >&2
  fi
}

load_settings() {  # read as text and never run, so nothing in the file can do anything
  local line name why
  if [ -f "$SETTINGS_FILE" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      name="${line%%=*}"
      case "$line" in
        '') continue ;;
        *=*) why="$(refusal "$name" "${line#*=}")" ;;
        *) name="a line"; why="is no setting" ;;
      esac
      if [ -n "$why" ]; then
        log "left out of the saved settings: $name $why" >&2
        continue
      fi
      export "$name=${line#*=}"
      LOADED="$LOADED $name"
    done <"$SETTINGS_FILE"
  fi
  # Not the stack's own 8081, which is also the Metro bundler's.
  export MOCK_PORT="${MOCK_PORT:-8091}"
  # The stack's own names and functions: PG_BIN, LOGS, psql_as_salience and so on. It starts nothing.
  # shellcheck source=dev-local-stack.sh
  source "${SELF%/*}/dev-local-stack.sh" functions "$SERVICE_DIR"
  export PG_BIN
}

# --- launchd, on a Mac

xml() { printf '%s' "$1" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g'; }

print_plist() {
  # AbandonProcessGroup: a supervisor that dies does not take the stack with it, and the next one finds it running.
  # ExitTimeOut: a clean stop of the stack can take a while. Interactive: launchd slows other jobs down, and this one
  # makes videos.
  cat <<END
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>/bin/bash</string><string>$(xml "$RUNS")</string><string>run</string></array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>SERVICE_STATE_DIR</key><string>$(xml "$SERVICE_DIR")</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>60</integer>
  <key>AbandonProcessGroup</key><true/>
  <key>ExitTimeOut</key><integer>120</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$(xml "$SERVICE_DIR/logs/service-launchd.log")</string>
  <key>StandardErrorPath</key><string>$(xml "$SERVICE_DIR/logs/service-launchd.log")</string>
</dict>
</plist>
END
}

loaded() { launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; }

unload() {  # and wait until it is gone, since launchd answers before the stack has stopped
  local i=0
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  while loaded; do
    i=$((i + 1))
    [ "$i" -le 130 ] || fail "launchd still has $LABEL; see $SERVICE_DIR/logs/service.log"
    sleep 1
  done
}

has_started() {  # whether the supervisor runs, given some time
  local i
  for i in 1 2 3 4 5 6 7 8 9 10; do
    if supervised; then return 0; fi
    sleep 1
  done
  return 1
}

start_agent() {
  mkdir -p "${PLIST%/*}"
  print_plist >"$PLIST"
  plutil -lint "$PLIST" >/dev/null || fail "the plist is not right: $PLIST"
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
  if has_started; then return 0; fi
  # Not left there to fail again each minute.
  unload
  rm -f "$PLIST"
  fail "launchd took it, but the supervisor did not run, so it is taken out again. See
$SERVICE_DIR/logs/service-launchd.log. If it says \"Operation not permitted\", macOS keeps what launchd starts out of
$SERVICE_DIR; see docs/guide/always-on.md."
}

# --- systemd, on Linux

unit_word() {  # a quoted word of a unit file, where % begins a name that systemd fills in
  printf '"%s"' "$(printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g; s/%/%%/g')"
}

print_unit() {
  # KillMode: a supervisor that dies does not take the stack with it, and the next one finds it running. A clean stop
  # stops the stack itself, which can take a while.
  cat <<END
[Unit]
Description=Salience, the local stack
StartLimitIntervalSec=0

[Service]
ExecStart=/bin/bash $(unit_word "$RUNS" | sed 's/\$/$$/g') run
Environment=$(unit_word "PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$HOME/.local/bin:$HOME/.temporalio/bin")
Environment=$(unit_word "SERVICE_STATE_DIR=$SERVICE_DIR")
Restart=always
RestartSec=60
KillMode=process
TimeoutStopSec=120

[Install]
WantedBy=default.target
END
}

stop_unit() {
  systemctl --user stop "$UNIT" 2>/dev/null || true  # there may be none yet
  if systemctl --user is-active --quiet "$UNIT"; then fail "systemd still runs $UNIT; see $SERVICE_DIR/logs/service.log"; fi
}

start_unit() {
  mkdir -p "${UNIT_FILE%/*}"
  print_unit >"$UNIT_FILE"
  systemctl --user daemon-reload
  systemctl --user enable "$UNIT"
  systemctl --user start "$UNIT"
  has_started || fail "systemd took it, but the supervisor does not run. See: journalctl --user -u $UNIT"
}

uninstall_unit() {
  systemctl --user disable --now "$UNIT" 2>/dev/null || true
  if systemctl --user is-active --quiet "$UNIT"; then fail "systemd still runs $UNIT; see $SERVICE_DIR/logs/service.log"; fi
  rm -f "$UNIT_FILE"
  systemctl --user daemon-reload
}

# --- Either of them

print_service() {
  case "$SYSTEM" in
    Darwin) print_plist ;;
    Linux) print_unit ;;
    *) by_hand "there is no service for $SYSTEM" ;;
  esac
}

copy_code() {  # beside the copy in use. Work on the checkout then never reaches what runs, and macOS lets nothing
  # that launchd starts read the Desktop, Documents and Downloads folders, where a checkout often is.
  local part
  rm -rf "$APP.new"
  mkdir -p "$APP.new"
  for part in src scripts tools migrations alembic.ini .venv; do cp -Rp "$CODE/$part" "$APP.new/"; done
  find "$APP.new/src" "$APP.new/scripts" "$APP.new/migrations" -type d -name __pycache__ -prune -exec rm -rf {} +
  date '+%Y-%m-%d %H:%M' >"$APP.new/copied"
}

can_be_copied() {
  local name
  [ -x "$CODE/.venv/bin/python" ] || fail "there is no $CODE/.venv yet, which the service needs; see README.md"
  for name in $LOADED; do
    case "${!name}" in
      *"$CODE/"*) fail "$name names something in $CODE, which the service does not use. It runs a copy: write $APP there" ;;
    esac
  done
}

install_service() {
  [ -f "$SETTINGS_FILE" ] || fail "no settings are saved yet: run save-settings first, with the variables that up is given"
  # Whatever can be wrong is found before anything is stopped.
  case "$SYSTEM" in
    Darwin) ;;
    Linux) systemctl --user show-environment >/dev/null 2>&1 || by_hand "systemd does not answer for this user" ;;
    *) by_hand "there is no service for $SYSTEM" ;;
  esac
  mkdir -p "$SERVICE_DIR/logs"
  if [ "$CODE" != "$APP" ]; then can_be_copied; copy_code; fi
  if [ "$SYSTEM" = Linux ]; then stop_unit; elif loaded; then unload; fi
  "$STACK" down "$SERVICE_DIR"  # also one that was started by hand, so that every part runs the same code
  if [ "$CODE" != "$APP" ]; then rm -rf "$APP"; mv "$APP.new" "$APP"; fi
  if [ "$SYSTEM" = Darwin ]; then start_agent; else start_unit; fi
  echo "installed: the stack runs from now on, and after each login. Its log: $SERVICE_DIR/logs/service.log"
  if [ "$SYSTEM" = Linux ] && [ "$(loginctl show-user "$(id -un)" -p Linger 2>/dev/null)" != Linger=yes ]; then
    echo "to have it start with the computer, before anybody logs in, and go on after a logout: loginctl enable-linger"
  fi
}

uninstall_service() {
  case "$SYSTEM" in
    Darwin) unload; rm -f "$PLIST" ;;
    Linux) uninstall_unit ;;
    *) by_hand "there is no service for $SYSTEM" ;;
  esac
  echo "uninstalled; the stack is stopped and does not start by itself any more"
}

service_line() {
  case "$SYSTEM" in
    Darwin) if loaded; then echo "LaunchAgent: loaded"; else echo "LaunchAgent: not loaded"; fi ;;
    Linux)
      if systemctl --user is-active --quiet "$UNIT" 2>/dev/null; then
        echo "systemd service: running"
      else
        echo "systemd service: not running"
      fi
      ;;
  esac
}

# --- The supervisor

lock() {  # hold file 9 for as long as this shell has it open; what the shell starts must not get it
  exec 9>>"$SERVICE_DIR/service.lock"
  if command -v flock >/dev/null 2>&1; then flock -n 9; return; fi  # Linux has it, and a Mac has perl
  /usr/bin/perl -e 'use Fcntl ":flock"; open(my $f, ">>&=", 9) or exit 1; exit(flock($f, LOCK_EX | LOCK_NB) ? 0 : 1)'
}

supervised() { [ -d "$SERVICE_DIR" ] && ! (lock); }

child=""
napping=""

run_child() {  # in the background, so that a stop is noticed meanwhile
  local status=0
  "$@" 9>&- &
  child=$!
  wait "$child" || status=$?
  child=""
  return "$status"
}

stop_service() {
  local i=0
  trap '' TERM INT HUP
  log "stopping"
  if [ -n "$napping" ]; then kill "$napping" 2>/dev/null || true; fi
  if [ -n "$child" ]; then
    # An up that is cut off could leave a process that no pid file names, so it gets some time.
    while kill -0 "$child" 2>/dev/null && [ "$i" -lt 20 ]; do sleep 1; i=$((i + 1)); done
    kill "$child" 2>/dev/null || true
  fi
  "$STACK" down "$SERVICE_DIR" 9>&- || log "down failed"
  log "stopped"
  exit 0
}

nap() {  # fails when far more time went by than it slept: the computer was asleep, or its clock was set
  local before gone
  before="$(date +%s)"
  sleep "$EVERY" 9>&- &
  napping=$!
  wait "$napping" || true
  napping=""
  gone=$(($(date +%s) - before))
  if [ "$gone" -ge 0 ] && [ "$gone" -le $((EVERY + 60)) ]; then return 0; fi
  log "this computer slept, or its clock was set: $gone s went by"
  return 1
}

look_after_stack() {  # sets missing; starts what is missing, after a pause that doubles up to 30 looks
  local now pause
  if ! missing="$("$STACK" missing "$SERVICE_DIR" 2>/dev/null 9>&-)"; then
    missing=unknown
    if [ -z "$blind" ]; then log "cannot check the stack, so nothing is started; try: $STACK status"; fi
    blind=1
    return 0
  fi
  blind=""
  missing="$(printf '%s' "$missing" | tr '\n' ' ')"
  now="$(date +%s)"
  if [ -z "$missing" ]; then
    if [ "$tries" -gt 0 ] && [ $((now - tried_at)) -ge $((EVERY * 20)) ]; then tries=0; fi
    return 0
  fi
  [ "$now" -ge "$try_at" ] || return 0
  pause=$((EVERY << tries))
  if [ "$pause" -gt $((EVERY * 30)) ]; then pause=$((EVERY * 30)); else tries=$((tries + 1)); fi
  log "not running: $missing"
  if run_child "$STACK" up "$SERVICE_DIR"; then
    log "the stack is up"
  else
    log "up failed; the next try is in $pause s"
  fi
  tried_at="$(date +%s)"
  try_at=$((tried_at + pause))
}

turn_logs() {  # copied and emptied, since a running process keeps its file open
  local file i
  for file in "$LOGS"/*.log; do
    [ -f "$file" ] && [ "$(size_of "$file")" -gt "$LOG_LIMIT" ] || continue
    for i in 2 1; do
      if [ -f "$file.$i" ]; then mv -f "$file.$i" "$file.$((i + 1))"; fi
    done
    if cp -p "$file" "$file.1"; then : >"$file"; else log "could not copy $file"; fi
  done
}

daily_backup() {  # when the newest is a day old; after a failure again in an hour
  case "$missing" in *postgres* | unknown) return 0 ;; esac
  [ "$(date +%s)" -ge "$backup_at" ] || return 0
  [ -z "$(find "$BACKUPS" -name 'salience-*.dump' -mmin -1440 2>/dev/null)" ] || return 0
  if ! run_child /bin/bash "$SELF" backup; then backup_at=$(($(date +%s) + 3600)); fi
}

free_gb() { df -kP "$SERVICE_DIR" | awk 'NR == 2 { print int($4 / 1048576) }'; }

watch_space() {  # told once an hour
  local free
  free="$(free_gb)"
  if [ "$free" -lt "$LOW_GB" ] && [ "$(date +%s)" -ge "$space_at" ]; then
    log "warning: only $free GB are free"
    space_at=$(($(date +%s) + 3600))
  fi
}

run_service() {
  umask 077
  mkdir -p "$SERVICE_DIR/logs"
  lock || fail "another supervisor already looks after $SERVICE_DIR"
  echo "the log is $SERVICE_DIR/logs/service.log"
  exec >>"$SERVICE_DIR/logs/service.log" 2>&1
  trap stop_service TERM INT HUP
  load_settings
  ulimit -n 10240 2>/dev/null || true  # launchd gives 256, and systemd 1024
  log "watching the stack in $SERVICE_DIR"
  missing="" blind="" tries=0 tried_at=0 try_at=0 backup_at=0 space_at=0
  while :; do
    look_after_stack
    turn_logs
    daily_backup
    watch_space
    # After a sleep everything gets one more nap to wake up in, and what was slow before it does not count.
    until nap; do tries=0 tried_at=0 try_at=0 backup_at=0 space_at=0; done
  done
}

# --- Backups

backup() {  # folder
  local folder="$1" name
  umask 077
  mkdir -p "$folder"
  find "$folder" -name '.salience-*.part' -mmin +1440 -delete  # of a backup that was cut off by a power cut
  name="salience-$(date -u +%Y%m%d-%H%M%S).dump"
  part="$folder/.$name.$$.part"
  trap 'rm -f "$part"' EXIT
  # Read back whole: the list alone does not see a file that was cut off.
  if ! PGPASSWORD="$PG_PASSWORD" "$PG_BIN/pg_dump" -h 127.0.0.1 -p "$PG_PORT" -U salience -d salience -Fc -f "$part" \
    || ! "$PG_BIN/pg_restore" --list "$part" >/dev/null || ! "$PG_BIN/pg_restore" -f /dev/null "$part"; then
    fail "backup failed; the older ones are kept"
  fi
  mv "$part" "$folder/$name"
  log "backup: $folder/$name ($(($(size_of "$folder/$name") / 1024)) KB)"
  find "$folder" -maxdepth 1 -name 'salience-*.dump' | sort -r | tail -n +$((KEEP_BACKUPS + 1)) \
    | while IFS= read -r name; do rm -f "$name"; done
}

newest_backup() {  # folder
  [ -d "$1" ] || return 0
  find "$1" -maxdepth 1 -name 'salience-*.dump' | sort | tail -1
}

restore_test() {  # folder: the newest backup goes into a database of its own, which is dropped again
  local dump counts table rows restored wrong=0
  dump="$(newest_backup "$1")"
  [ -n "$dump" ] || fail "there is no backup in $1"
  # A row of COPY text is always one line, so the lines of each table are its rows.
  counts="$("$PG_BIN/pg_restore" --data-only -f - "$dump" | LC_ALL=C awk '
    !table && /^COPY / { table = $2; rows = 0; next }
    table && /^\\\.$/ { if (table ~ /^public\.base_/) print substr(table, 8), rows; table = ""; next }
    table { rows++ }')"
  [ -n "$counts" ] || fail "$dump has no base tables"
  scratch="salience_restore_test_$(date -u +%Y%m%d%H%M%S)_$$"
  psql_as_salience -d postgres -qAt -c "CREATE DATABASE $scratch" >/dev/null
  trap 'psql_as_salience -d postgres -qAt -c "DROP DATABASE IF EXISTS $scratch WITH (FORCE)" >/dev/null' EXIT
  PGPASSWORD="$PG_PASSWORD" "$PG_BIN/pg_restore" -h 127.0.0.1 -p "$PG_PORT" -U salience -d "$scratch" \
    --exit-on-error "$dump" >/dev/null || fail "$dump could not be restored"
  while read -r table rows; do
    restored="$(psql_as_salience -d "$scratch" -qAt -c "SELECT count(*) FROM public.$table")"
    if [ "$restored" != "$rows" ]; then
      echo "$table: $rows in the backup, $restored restored" >&2
      wrong=1
    fi
  done <<<"$counts"
  [ "$wrong" = 0 ] || fail "$dump did not come back whole"
  echo "restored $dump: $(wc -l <<<"$counts" | tr -d ' ') base tables with" \
    "$(awk '{ n += $2 } END { print n }' <<<"$counts") rows, the same as in the backup"
}

service_status() {
  local name newest
  service_line
  if supervised; then echo "supervisor: running"; else echo "supervisor: not running"; fi
  if [ -f "$APP/copied" ]; then echo "code: $APP, copied $(cat "$APP/copied")"; fi
  echo "saved settings:${LOADED:- none}"
  for name in $LOADED; do echo "  $name=${!name}"; done
  newest="$(newest_backup "$BACKUPS")"
  echo "newest backup: ${newest:-none}"
  if [ -d "$SERVICE_DIR" ]; then echo "free space: $(free_gb) GB"; fi
  "$STACK" status "$SERVICE_DIR"
}

# One block to the end, so that bash has read it all before it runs, and a file that changes meanwhile does no harm.
case "${1:-}" in
  save-settings) save_settings; exit ;;
  print-service) print_service; exit ;;
  install) load_settings; install_service; exit ;;
  uninstall) uninstall_service; exit ;;
  run) run_service; exit ;;
  status) load_settings; service_status; exit ;;
  backup) load_settings; backup "${2:-$BACKUPS}"; exit ;;
  restore-test) load_settings; restore_test "${2:-$BACKUPS}"; exit ;;
  *) echo "usage: $0 save-settings|install|uninstall|status|run|print-service|backup [DIR]|restore-test [DIR]" >&2; exit 2 ;;
esac
