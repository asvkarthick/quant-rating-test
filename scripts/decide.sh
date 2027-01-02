#!/usr/bin/env bash
# NEW v2.10.1 - one pipeline to decide the signal rules, with the decision rules fixed in advance:
#
#   1. size     how many stocks to hold          max_open in $SIZES (sector cap scales with N)
#   2. cadence  BUY every day or on Fridays      2 x 2 on daily scoring at the chosen size (+ Friday batch)
#   3. swap     when to swap a holding out       swap_margin in $MARGINS x swap_min_days in $MINDAYS, + off
#   4. final    the chosen rules vs today's      daily, both periods, pass rules vs SPY / QQQ / RSP
#
# Each stage reads the previous stage's decision from $OUT/decision.json, which
# scripts/decision_report.py writes after every stage (with $OUT/decision.html).
#
#   bash scripts/decide.sh all                  # everything (in-sample 2022-2026 + out-of-sample 2017-2021)
#   bash scripts/decide.sh size                 # one stage; then cadence, swap, final
#   bash scripts/decide.sh report               # rebuild decision.json / decision.html from finished runs
#   JOBS=4 bash scripts/decide.sh all           # 4 backtests at a time (after the first one of each period)
#   EXTRA_ARGS="--offline --limit 40 --years 1" SIZES="10 20" MARGINS=0.75 MINDAYS=28 \
#       OUT=/tmp/dec JOBS=2 bash scripts/decide.sh all        # smoke test on synthetic data
#
# Settings (environment):
#   PERIODS="is oos"  SIZES="10 20 30 40 60 80"  MARGINS="0.5 0.75 1.0 1.5"  MINDAYS="28 63"
#   SIZE_FREQ=weekly (size sweep; weekly ~ daily, see D4 vs W0)  SWAP_FREQ=daily  PREFER=daily|weekly
#   (PREFER decides the BUY cadence when the test finds no material difference)
# Model output for an educational project, not investment advice.
set -euo pipefail
cd "$(dirname "$0")/.."
STAGE="${1:-all}"
OUT="${OUT:-decision}"
PY="${PY:-python}"
JOBS="${JOBS:-1}"
PERIODS="${PERIODS:-is oos}"
SIZES="${SIZES:-10 20 30 40 60 80}"
MARGINS="${MARGINS:-0.5 0.75 1.0 1.5}"
MINDAYS="${MINDAYS:-28 63}"
SIZE_FREQ="${SIZE_FREQ:-weekly}"
SWAP_FREQ="${SWAP_FREQ:-daily}"
export PREFER="${PREFER:-daily}"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$PWD/.cache}"
mkdir -p "$OUT"

period_args() {
  case "$1" in
    is)  echo "--years 5 --end ${IS_END:-2026-12-30}" ;;
    oos) echo "--start 2017-01-01 --end 2021-12-31" ;;
    *)   echo "unknown period $1" >&2; exit 2 ;;
  esac
}
cap() { local c=$(( (3 * $1 + 21) / 22 )); [ "$c" -lt 4 ] && c=4; echo "$c"; }   # max(4, ceil(1.5 N / 11))
dec() { $PY -c "import json,sys; d=json.load(open('$OUT/decision.json')); v=d.get('$1'); print(v if v is not None else '')"; }
dec_args() { $PY -c "import json,shlex; d=json.load(open('$OUT/decision.json')); print(' '.join(shlex.quote(a) for a in d.get('$1') or []))"; }

declare -A WARM
runone() {   # runone <dir> <freq> <args...>
  local dir="$1" f="$2"; shift 2
  if $PY -m quantrating backtest --market us --freq "$f" --no-history "$@" ${EXTRA_ARGS:-} --out "$dir" > "$dir.log" 2>&1; then
    echo "   done: $dir ($(grep -Eo 'done in [0-9.]+ ?s' "$dir.log" | tail -1))"
  else
    echo "   FAILED: $dir (see $dir.log)"
  fi
}
launch() {   # launch <period> <dir> <freq> <args...>  (first run of a period in the foreground: fills the cache)
  local p="$1" dir="$2"; shift 2
  if [ -f "$dir/us/summary.json" ] && [ -z "${FORCE:-}" ]; then echo "   skip: $dir (done; FORCE=1 to re-run)"; return; fi
  mkdir -p "$(dirname "$dir")"
  echo "== $dir: $*"
  if [ "$JOBS" -le 1 ] || [ -z "${WARM[$p]:-}" ]; then
    runone "$dir" "$@"; WARM[$p]=1
  else
    while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do sleep 5; done
    runone "$dir" "$@" &
  fi
}
report() { wait; $PY scripts/decision_report.py "$OUT"; }

stage_size() {
  echo "### stage 1: list size ($SIZES, $SIZE_FREQ)"
  for p in $PERIODS; do
    read -r -a PA <<< "$(period_args "$p")"
    for n in $SIZES; do
      launch "$p" "$OUT/size/$p/N$n" "$SIZE_FREQ" "${PA[@]}" --rule "buy.max_open=$n" --rule "buy.max_per_sector=$(cap "$n")"
    done
  done
  report
}

stage_cadence() {
  local n; n="$(dec size)"; [ -n "$n" ] || { echo "run the size stage first" >&2; exit 2; }
  echo "### stage 2: BUY cadence at $n stocks (daily scoring)"
  local S=(--rule "buy.max_open=$n" --rule "buy.max_per_sector=$(cap "$n")")
  local FRI=(--rule 'buy.weekdays=[4]')
  local SLOW=(--rule 'sell.confirm_days={"Sell":10,"Strong Sell":5}')
  for p in $PERIODS; do
    read -r -a PA <<< "$(period_args "$p")"
    local b="$OUT/cadence/$p"
    launch "$p" "$b/D1" daily "${PA[@]}" "${S[@]}"
    launch "$p" "$b/D2" daily "${PA[@]}" "${S[@]}" "${FRI[@]}"
    launch "$p" "$b/D3" daily "${PA[@]}" "${S[@]}" "${SLOW[@]}"
    launch "$p" "$b/D4" daily "${PA[@]}" "${S[@]}" "${FRI[@]}" "${SLOW[@]}"
    launch "$p" "$b/D5" daily "${PA[@]}" "${S[@]}" "${FRI[@]}" --rule buy.max_new_per_day=5
  done
  report
}

stage_swap() {
  local n; n="$(dec size)"; [ -n "$n" ] || { echo "run the size stage first" >&2; exit 2; }
  local CA; eval "CA=($(dec_args rules_cadence))"
  echo "### stage 3: swap rule at $n stocks, cadence: ${CA[*]:-BUY every day}"
  local S=(--rule "buy.max_open=$n" --rule "buy.max_per_sector=$(cap "$n")")
  for p in $PERIODS; do
    read -r -a PA <<< "$(period_args "$p")"
    launch "$p" "$OUT/swap/$p/off" "$SWAP_FREQ" "${PA[@]}" "${S[@]}" ${CA[@]+"${CA[@]}"}
    for m in $MARGINS; do
      for d in $MINDAYS; do
        launch "$p" "$OUT/swap/$p/m${m}_d${d}" "$SWAP_FREQ" "${PA[@]}" "${S[@]}" ${CA[@]+"${CA[@]}"} \
               --rule "sell.swap_margin=$m" --rule "sell.swap_min_days=$d"
      done
    done
  done
  report
}

stage_final() {
  local ALL; eval "ALL=($(dec_args rules_all))"
  [ "${#ALL[@]}" -gt 0 ] || { echo "run the size, cadence and swap stages first" >&2; exit 2; }
  echo "### stage 4: final check, daily: today's rules vs ${ALL[*]}"
  for p in $PERIODS; do
    read -r -a PA <<< "$(period_args "$p")"
    launch "$p" "$OUT/final/$p/today" daily "${PA[@]}"
    launch "$p" "$OUT/final/$p/chosen" daily "${PA[@]}" "${ALL[@]}"
  done
  wait
  local CMP=(--slots); case "${EXTRA_ARGS:-}" in *--offline*) CMP+=(--offline) ;; esac
  $PY scripts/compare_experiments.py "$OUT/final" "${CMP[@]}" || true
  report
}

case "$STAGE" in
  size)    stage_size ;;
  cadence) stage_cadence ;;
  swap)    stage_swap ;;
  final)   stage_final ;;
  report)  report ;;
  all)     stage_size; stage_cadence; stage_swap; stage_final ;;
  *)       echo "usage: $0 all|size|cadence|swap|final|report" >&2; exit 2 ;;
esac
