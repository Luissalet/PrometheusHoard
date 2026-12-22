#!/bin/bash
# Runs one heavy task on a Spark: installs what its kind needs the first time and then runs it.
#   run_task.sh KIND VERSION KIND_FOLDER TASK_FOLDER      (TALLER_ROOT, TALLER_ENV in the environment)
set -u
KIND=$1; VERSION=$2; K=$(eval echo "$3"); TASK=$(eval echo "$4"); W=$TALLER_ROOT; T=$W/tools
. "$W/env.sh" || { echo "ERROR: this Spark is not prepared ($W/env.sh)"; exit 90; }
export K KIND W T TASK TALLER_ROOT; mkdir -p "$T/kinds/$KIND" "$T/envs" "$T/models"
MARK=$T/kinds/$KIND/.ready-$VERSION; PY=$T/qa/bin/python
say() { printf '@@{"progress":%s,"es":"%s","en":"%s"}\n' "$1" "$2" "$3"; }
export -f say
if [ -n "${TALLER_ENV:-}" ]; then
  E=$T/envs/$TALLER_ENV-$(sha256sum "$K/env.txt" | cut -c1-10); PY=$E/bin/python
  if [ ! -f "$E/.ready" ]; then
    say 0.01 "Instalando el entorno (la primera vez, unos minutos)" "Installing the environment (the first time, a few minutes)"
    (
      flock 9
      [ -f "$E/.ready" ] && exit 0
      [ -x "$PY" ] || uv venv -q -p 3.13 "$E" || exit 1
      uv pip install -q -p "$PY" -r "$K/env.txt" && touch "$E/.ready"
    ) 9> "$T/envs/.lock" || { echo "ERROR: the environment $TALLER_ENV was not installed"; exit 91; }
  fi
fi
export PY
if [ ! -f "$MARK" ]; then
  if [ -f "$K/install.sh" ]; then
    say 0.02 "Instalando lo que hace falta (la primera vez)" "Installing what it needs (the first time)"
    ( flock 9; [ -f "$MARK" ] || bash "$K/install.sh" ) 9> "$T/kinds/$KIND/.lock" || { echo "ERROR: $KIND was not installed"; exit 92; }
  fi
  touch "$MARK"
fi
printf '@@{"progress":0.03,"es":"En marcha","en":"Running","installed":true}\n'
# The GPU shares the memory with the disk cache and does not take it back by itself: it is given back first when there is little left free.
if [ -n "${TALLER_GPU_GB:-}" ] && [ "$(awk '/^MemFree:/{print int($2/1048576)}' /proc/meminfo)" -lt $((TALLER_GPU_GB + 4)) ]; then
  sync; echo 1 | sudo -n tee /proc/sys/vm/drop_caches >/dev/null 2>&1 || true
fi
cd "$TASK" && exec "$PY" -u "$K/run.py" "$TASK/task.json" < /dev/null
