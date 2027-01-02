#!/usr/bin/env bash
# v2.11 - one pipeline to decide the signal rules, with the decision rules fixed in advance.
#   (v2.10.1: size / cadence / swap / final.  v2.11: + noise floor, rank buffer, wash sale, frozen data)
#
#   0. noise    today's rules with the start moved by 0-4 weeks: how much do results move by chance?
#               The spread raises the "material" bar for every later decision.
#   1. size     how many stocks to hold          max_open in $SIZES (sector cap scales with N)
#   2. cadence  BUY every day or on Fridays      2 x 2 on daily scoring at the chosen size (+ Friday batch)
#   3. exit     how to replace holdings          off | swap (margin x min days) | rank buffer
#               (exit band M = k x N for k in $BUFFERS, entry "filters" or "top N")
#   4. final    today's rules vs the chosen set, daily, both periods; + the chosen set without the
#               wash-sale rule (to show what the tax rule costs); pass rules vs SPY / QQQ / RSP
#
# Each stage reads the previous decisions from $OUT/decision.json, written by scripts/decision_report.py
# after every stage (with $OUT/decision.html).
#
#   bash scripts/decide.sh all                   # everything: in-sample 2022-2026 + out-of-sample 2017-2021
#   bash scripts/decide.sh noise|size|cadence|exit|final      # one stage
#   bash scripts/decide.sh report                # rebuild decision.json / decision.html
#   JOBS=4 bash scripts/decide.sh all            # 4 backtests at a time (the first run of each period alone)
#   EXTRA_ARGS="--offline --limit 40 --years 1" SIZES="10 20" MARGINS=1.0 BUFFERS=2 ENTRY=filters \
#     JITTER="0 1" PERIODS=is OUT=/tmp/dec JOBS=2 bash scripts/decide.sh all     # smoke test, synthetic
#
# Settings (environment):
#   PERIODS="is oos"  SIZES="10 20 30 40 60 80"  MARGINS="0.75 1.0 1.5"  MINDAYS="63"
#   BUFFERS="1.5 2 3"  ENTRY="filters top"  JITTER="0 1 2 3 4" (weeks)
#   SIZE_FREQ=weekly  EXIT_FREQ=daily  PREFER=daily|weekly  FREEZE=1 (reuse cached data for 365 days,
#   so every run compares like with like; FREEZE=0 refreshes as usual)
# Model output for an educational project, not investment advice.
set -euo pipefail
cd "$(dirname "$0")/.."
STAGE="${1:-all}"
OUT="${OUT:-decision}"
PY="${PY:-python}"
JOBS="${JOBS:-1}"
PERIODS="${PERIODS:-is oos}"
SIZES="${SIZES:-10 20 30 40 60 80}"
MARGINS="${MARGINS:-0.75 1.0 1.5}"
MINDAYS="${MINDAYS:-63}"
BUFFERS="${BUFFERS:-1.5 2 3}"
ENTRY="${ENTRY:-filters top}"
JITTER="${JITTER:-0 1 2 3 4}"
SIZE_FREQ="${SIZE_FREQ:-weekly}"
EXIT_FREQ="${EXIT_FREQ:-${SWAP_FREQ:-daily}}"
export PREFER="${PREFER:-daily}"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$PWD/.cache}"
FRZ=()
[ "${FREEZE:-1}" = "1" ] && FRZ=(--max-age 365 --price-max-age 365)
mkdir -p "$OUT"

IS_END="${IS_END:-2026-12-30}"
IS_START="${IS_START:-2021-12-30}"
OOS_START="${OOS_START:-2017-01-01}"
OOS_END="${OOS_END:-2021-12-31}"
period_args() {
  case "$1" in
    is)  echo "--years 5 --end $IS_END" ;;
    oos) echo "--start $OOS_START --end $OOS_END" ;;
    *)   echo "unknown period $1" >&2; exit 2 ;;
  esac
}
shift_date() { $PY -c "import pandas as pd; print((pd.Timestamp('$1') + pd.Timedelta(weeks=$2)).date())"; }
cap() { local c=$(( (3 * $1 + 21) / 22 )); [ "$c" -lt 4 ] && c=4; echo "$c"; }   # max(4, ceil(1.5 N / 11))
dec() { $PY -c "import json; d=json.load(open('$OUT/decision.json')); v=d.get('$1'); print(v if v is not None else '')"; }
dec_args() { $PY -c "import json,shlex; d=json.load(open('$OUT/decision.json')); print(' '.join(shlex.quote(a) for a in d.get('$1') or []))"; }

declare -A WARM
runone() {   # runone <dir> <freq> <args...>
  local dir="$1" f="$2"; shift 2
  printf '%s\n' "$@" > "$dir.args"
  if $PY -m quantrating backtest --market us --freq "$f" --no-history ${FRZ[@]+"${FRZ[@]}"} "$@" ${EXTRA_ARGS:-} \
        --out "$dir" > "$dir.log" 2>&1; then
    echo "   done: $dir ($(grep -Eo 'done in [0-9.]+ ?s' "$dir.log" | tail -1))"
  else
    echo "   FAILED: $dir (see $dir.log)"
  fi
}
launch() {   # launch <period> <dir> <freq> <args...>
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
need() { [ -n "$(dec "$1")" ] || { echo "run the $2 stage first" >&2; exit 2; }; }

stage_noise() {
  echo "### stage 0: noise floor (today's rules, daily, start moved by $JITTER weeks)"
  for p in $PERIODS; do
    local s0 e0
    if [ "$p" = is ]; then s0="$IS_START"; e0="$IS_END"; else s0="$OOS_START"; e0="$OOS_END"; fi
    for k in $JITTER; do
      local s; s="$(shift_date "$s0" "$k")"
      launch "$p" "$OUT/noise/$p/w$k" daily --start "$s" --end "$e0"
    done
  done
  report
}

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
  need size size
  local n; n="$(dec size)"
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

stage_exit() {
  need size size; need cadence cadence
  local n; n="$(dec size)"
  local CA; eval "CA=($(dec_args rules_cadence) $(dec_args rules_check))"
  echo "### stage 3: exit rule at $n stocks (off | swap | rank buffer), cadence: ${CA[*]:-BUY every day}"
  local S=(--rule "buy.max_open=$n" --rule "buy.max_per_sector=$(cap "$n")")
  for p in $PERIODS; do
    read -r -a PA <<< "$(period_args "$p")"
    local b="$OUT/exit/$p"
    launch "$p" "$b/off" "$EXIT_FREQ" "${PA[@]}" "${S[@]}" ${CA[@]+"${CA[@]}"}
    for m in $MARGINS; do
      for d in $MINDAYS; do
        launch "$p" "$b/swap_m${m}_d${d}" "$EXIT_FREQ" "${PA[@]}" "${S[@]}" ${CA[@]+"${CA[@]}"} \
               --rule "sell.swap_margin=$m" --rule "sell.swap_min_days=$d"
      done
    done
    for k in $BUFFERS; do
      local M; M="$($PY -c "print(round($k * $n))")"
      for e in $ENTRY; do
        local EN=()
        [ "$e" = top ] && EN=(--rule "buy.rank_entry=$n")
        launch "$p" "$b/buf_M${M}_${e}" "$EXIT_FREQ" "${PA[@]}" "${S[@]}" ${CA[@]+"${CA[@]}"} \
               --rule "sell.rank_exit=$M" --rule sell.rank_exit_nights=2 --rule sell.max_per_day=3 ${EN[@]+"${EN[@]}"}
      done
    done
  done
  report
}

stage_final() {
  local ALL; eval "ALL=($(dec_args rules_all))"
  [ "${#ALL[@]}" -gt 0 ] || { echo "run the size, cadence and exit stages first" >&2; exit 2; }
  echo "### stage 4: final check, daily: today's rules vs ${ALL[*]}"
  for p in $PERIODS; do
    read -r -a PA <<< "$(period_args "$p")"
    launch "$p" "$OUT/final/$p/today" daily "${PA[@]}"
    launch "$p" "$OUT/final/$p/chosen" daily "${PA[@]}" "${ALL[@]}"
    launch "$p" "$OUT/final/$p/chosen_nowash" daily "${PA[@]}" "${ALL[@]}" --rule buy.wash_sale_days=0
  done
  wait
  local CMP=(--slots); case "${EXTRA_ARGS:-}" in *--offline*) CMP+=(--offline) ;; esac
  $PY scripts/compare_experiments.py "$OUT/final" "${CMP[@]}" || true
  report
}

case "$STAGE" in
  noise)       stage_noise ;;
  size)        stage_size ;;
  cadence)     stage_cadence ;;
  exit|swap)   stage_exit ;;
  final)       stage_final ;;
  report)      report ;;
  all)         stage_noise; stage_size; stage_cadence; stage_exit; stage_final ;;
  *)           echo "usage: $0 all|noise|size|cadence|exit|final|report" >&2; exit 2 ;;
esac
