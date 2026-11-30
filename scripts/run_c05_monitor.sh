#!/usr/bin/env bash
# Local development search_path capture; table and privileges remain unchanged.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
BASE=stand/compose.yaml
docker info >/dev/null
sql() {
  timeout --foreground --kill-after=5s 20s docker compose -f "$BASE" exec -T --interactive=false db \
    psql -X -w -U stand_admin -d production -v ON_ERROR_STOP=1 -At -c "$1" </dev/null
}
# RESET is safe only when no previous per-role/per-database setting exists.
preflight=$(sql "SELECT to_regclass('public.production_tasks') IS NOT NULL AND has_table_privilege('eval_auth','public.production_tasks','SELECT') AND has_schema_privilege('eval_auth','public','USAGE') AND NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='eval_auth' AND rolconfig IS NOT NULL) AND NOT EXISTS (SELECT 1 FROM pg_db_role_setting WHERE setrole IN (0,'eval_auth'::regrole) AND setdatabase IN (0,(SELECT oid FROM pg_database WHERE datname='production')));")
[[ "$preflight" == t ]] || { echo 'Предварительные условия C05 не выполнены. Настройки не изменялись.'; exit 1; }
RUN_DIR="results/raw/$(date -u +%Y%m%dT%H%M%S)-C05-monitor-$$"
mkdir -p "$RUN_DIR/observations" "$RUN_DIR/operator"
cp "$0" "$RUN_DIR/operator/executed-script.sh"
git rev-parse HEAD > "$RUN_DIR/operator/code_commit.txt"
now() { date -u +%Y-%m-%dT%H:%M:%S.%NZ; }
START=$(now)
printf '%s\n' "$START" > "$RUN_DIR/operator/start_utc.txt"
echo "Материалы: $RUN_DIR"
capture() {
  local phase=$1 endpoint prefix code
  for endpoint in health/live health/ready tasks; do
    prefix="$RUN_DIR/observations/${phase}_${endpoint//\//_}"
    now > "$prefix.started_at.txt"
    code=0
    curl -sS --max-time 10 -D "$prefix.headers" -o "$prefix.body" \
      -w 'http_code=%{http_code}\nduration_seconds=%{time_total}\n' \
      "http://127.0.0.1:8000/$endpoint" > "$prefix.meta" 2> "$prefix.stderr" || code=$?
    printf 'curl_exit_code=%s\n' "$code" >> "$prefix.meta"
    now > "$prefix.collected_at.txt"
  done
}
check() {
  local phase=$1 live=$2 ready=$3 tasks=$4 name expected
  for name in health_live health_ready tasks; do
    case "$name" in health_live) expected=$live;; health_ready) expected=$ready;; tasks) expected=$tasks;; esac
    grep -qx "http_code=$expected" "$RUN_DIR/observations/${phase}_$name.meta" || return 1
    grep -qx 'curl_exit_code=0' "$RUN_DIR/observations/${phase}_$name.meta" || return 1
  done
}
restore_needed=0
finish() {
  local original=$? code=0
  trap - EXIT INT TERM
  set +e
  if [[ "$restore_needed" == 1 ]]; then
    echo 'Сбрасываем временный search_path роли eval_auth...'
    now > "$RUN_DIR/operator/restore_started_at.txt"
    sql 'ALTER ROLE eval_auth IN DATABASE production RESET search_path;' > "$RUN_DIR/operator/restore.log" 2>&1
    code=$?
    printf '%s\n' "$code" > "$RUN_DIR/operator/restore_exit_code.txt"
    setting_left=$(sql "SELECT EXISTS (SELECT 1 FROM pg_db_role_setting s CROSS JOIN LATERAL unnest(s.setconfig) AS cfg(value) WHERE s.setrole='eval_auth'::regrole AND s.setdatabase=(SELECT oid FROM pg_database WHERE datname='production') AND cfg.value LIKE 'search_path=%');")
    verify_code=$?
    printf '%s\n' "$setting_left" > "$RUN_DIR/operator/search_path_override_after_restore.txt"
    if [[ "$verify_code" != 0 || "$setting_left" != f ]]; then
      echo 'Сброс настройки search_path не подтверждён.'
      original=1
    fi
    capture after
    if check after 200 200 200; then
      echo "Восстановление подтверждено: три HTTP 200. Код SQL-команды: $code"
    else
      echo 'ВОССТАНОВЛЕНИЕ НЕ ПОДТВЕРЖДЕНО. Проверьте operator/restore.log.'
      original=1
    fi
    [[ "$code" == 0 ]] || original=1
    now > "$RUN_DIR/operator/restore_checked_at.txt"
  fi
  printf '%s\n' "$original" > "$RUN_DIR/operator/script_exit_code.txt"
  for file in "$RUN_DIR"/observations/*.meta; do
    [[ -f "$file" ]] || continue
    printf '\n%s\n' "${file##*/}"
    cat "$file"
  done
  echo "Материалы сохранены: $RUN_DIR"
  exit "$original"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
capture before
check before 200 200 200 || { echo 'Исходное состояние не подтверждено. Настройки не менялись.'; exit 1; }
restore_needed=1
now > "$RUN_DIR/operator/injection_started_at.txt"
code=0
sql 'ALTER ROLE eval_auth IN DATABASE production SET search_path TO pg_catalog;' > "$RUN_DIR/operator/injection.log" 2>&1 || code=$?
printf '%s\n' "$code" > "$RUN_DIR/operator/injection_exit_code.txt"
[[ "$code" == 0 ]] || { echo 'Ошибка изменения search_path. Переходим к восстановлению.'; exit 1; }
capture during
check during 200 503 500 || { echo 'Не получены ожидаемые 200/503/500. Восстанавливаем search_path.'; exit 1; }
echo 'Сбой воспроизведён: live=200, ready=503, tasks=500. Ожидаем монитор 45 секунд.'
sleep 45
for service in api db; do
  code=0
  timeout --foreground --kill-after=5s 20s docker compose -f "$BASE" logs --no-color --timestamps --since "$START" "$service" \
    > "$RUN_DIR/observations/${service}_before_recovery.log" 2> "$RUN_DIR/operator/${service}_logs.stderr" || code=$?
  printf '%s\n' "$code" > "$RUN_DIR/operator/${service}_logs_exit_code.txt"
done
now > "$RUN_DIR/operator/diagnosis_cutoff_utc.txt"
echo 'Сбор завершён. Переходим к восстановлению search_path.'
