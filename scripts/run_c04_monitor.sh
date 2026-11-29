#!/usr/bin/env bash
# Development feasibility capture, not an LLM experiment.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
BASE=stand/compose.yaml
GOOD=stand/compose.eval-auth.yaml
BAD=""
for path in "$BASE" "$GOOD"; do
  [[ -f "$path" ]] || { echo "Нет файла: $path"; exit 1; }
done
docker info >/dev/null
RUN_DIR="results/raw/$(date -u +%Y%m%dT%H%M%S)-C04-monitor-$$"
mkdir -p "$RUN_DIR/observations" "$RUN_DIR/operator"
echo "Материалы: $RUN_DIR"
now() { date -u +%Y-%m-%dT%H:%M:%S.%NZ; }
now > "$RUN_DIR/operator/start_utc.txt"
START=$(cat "$RUN_DIR/operator/start_utc.txt")
git rev-parse HEAD > "$RUN_DIR/operator/code_commit.txt"


cp "$0" "$RUN_DIR/operator/executed-script.sh"
printf '%s\n' 'integration_check; scenario known to operator; not independent model evaluation' \
  > "$RUN_DIR/operator/purpose.txt"

capture() {
  local phase=$1 endpoint name prefix code
  for endpoint in health/live health/ready tasks; do
    name="${endpoint//\//_}"
    prefix="$RUN_DIR/observations/${phase}_$name"
    now > "$prefix.started_at.txt"
    code=0
    curl -sS --max-time 10 -D "$prefix.headers" -o "$prefix.body" \
      -w 'http_code=%{http_code}\nduration_seconds=%{time_total}\n' \
      "http://127.0.0.1:8000/$endpoint" > "$prefix.meta" 2> "$prefix.stderr" || code=$?
    printf 'curl_exit_code=%s\n' "$code" >> "$prefix.meta"
    now > "$prefix.collected_at.txt"
  done
}
all_good() {
  local phase=$1 name
  for name in health_live health_ready tasks; do
    grep -qx 'http_code=200' "$RUN_DIR/observations/${phase}_$name.meta" || return 1
    grep -qx 'curl_exit_code=0' "$RUN_DIR/observations/${phase}_$name.meta" || return 1
  done
}
wait_live() {
  local attempt result
  for attempt in {1..10}; do
    result=$(curl -s --max-time 2 -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/health/live) || result=000
    [[ "$result" == 200 ]] && return 0
    sleep 1
  done
  return 1
}
summary() {
  local file
  for file in "$RUN_DIR"/observations/*.meta; do
    [[ -f "$file" ]] || continue
    printf '\n%s\n' "${file##*/}"
    cat "$file"
  done
}
restore_needed=0
finish() {
  local original=$? code=0 restored=1
  trap - EXIT INT TERM
  set +e
  if [[ "$restore_needed" == 1 ]]; then
    echo 'Восстанавливаем правильную конфигурацию API...'
    now > "$RUN_DIR/operator/restore_started_at.txt"
    timeout --foreground --kill-after=5s 30s docker compose -f "$BASE" -f "$GOOD" \
      up -d --no-deps --force-recreate api > "$RUN_DIR/operator/restore.log" 2>&1 </dev/null
    code=$?
    printf '%s\n' "$code" > "$RUN_DIR/operator/restore_exit_code.txt"
    wait_live
    capture after
    all_good after
    restored=$?
    now > "$RUN_DIR/operator/restore_checked_at.txt"
    if [[ "$restored" == 0 ]]; then
      echo "Восстановление подтверждено: три HTTP 200. Код команды Docker: $code"
      [[ "$code" == 0 ]] || original=1
    else
      echo 'ВОССТАНОВЛЕНИЕ НЕ ПОДТВЕРЖДЕНО. Сохраните вывод и журнал restore.log.'
      original=1
    fi
  fi
  printf '%s\n' "$original" > "$RUN_DIR/operator/script_exit_code.txt"
  if [[ -n "$BAD" ]]; then rm -f -- "$BAD"; fi
  summary
  echo "Материалы сохранены: $RUN_DIR"
  exit "$original"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

umask 077
BAD=$(mktemp /tmp/incident-c04-XXXXXX.json)
python3 src/make_dns_override.py "$BAD"

capture before
if ! all_good before; then
  echo 'Исходные проверки неуспешны. Сбой не вносился.'
  exit 1
fi
echo 'Три исходных HTTP 200 подтверждены. Меняем только имя узла БД в API.'
restore_needed=1
now > "$RUN_DIR/operator/injection_started_at.txt"
code=0
timeout --foreground --kill-after=5s 30s docker compose -f "$BASE" -f "$GOOD" -f "$BAD" \
  up -d --no-deps --force-recreate api > "$RUN_DIR/operator/injection.log" 2>&1 </dev/null || code=$?
printf '%s\n' "$code" > "$RUN_DIR/operator/injection_exit_code.txt"
now > "$RUN_DIR/operator/injection_finished_at.txt"
if [[ "$code" != 0 ]]; then
  echo "Команда внесения сбоя завершилась с кодом $code; переходим к восстановлению."
  exit 1
fi
wait_live || { echo 'API не отвечает на live'; exit 1; }
capture during
for file in "$RUN_DIR"/observations/during_*.meta; do
  grep -qx "curl_exit_code=0" "$file" || exit 1
done
if ! grep -qx 'http_code=200' "$RUN_DIR/observations/during_health_live.meta" ||
   ! grep -qx 'http_code=503' "$RUN_DIR/observations/during_health_ready.meta" ||
   ! grep -qx 'http_code=500' "$RUN_DIR/observations/during_tasks.meta"; then
  echo 'Ожидаемое сочетание 200/503/500 не получено. Восстанавливаем API.'
  exit 1
fi
echo 'Сбой воспроизведён: live=200, ready=503, tasks=500.'
echo 'Оставляем сбой на 45 секунд для монитора. Затем API восстановится.'
sleep 45
for service in api db; do
  code=0
  timeout --foreground --kill-after=5s 20s docker compose -f "$BASE" \
    logs --no-color --timestamps --since "$START" "$service" \
    > "$RUN_DIR/observations/${service}_before_recovery.log" \
    2> "$RUN_DIR/operator/${service}_logs.stderr" || code=$?
  printf '%s\n' "$code" > "$RUN_DIR/operator/${service}_logs_exit_code.txt"
  now > "$RUN_DIR/observations/${service}_before_recovery.collected_at.txt"
done
now > "$RUN_DIR/operator/diagnosis_cutoff_utc.txt"
echo 'Проверки и журналы сохранены. Срабатывает восстановление.'
# EXIT trap performs recovery and saves after checks, even on ordinary errors.
