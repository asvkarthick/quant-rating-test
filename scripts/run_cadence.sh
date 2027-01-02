#!/usr/bin/env bash
# NEW v2.10 - is a BUY every day or a BUY every week better?
#
# All runs except W0 score every trading day (--freq daily), like the live site, and change ONE
# thing at a time, so the effect of the BUY cadence is separated from how fast ratings are confirmed:
#
#                       BUY every day       BUY on Fridays only
#   fast checks (2 d)   D1  (= live site)   D2
#   slow checks (2 wk)  D3                  D4  (~ the weekly backtest; sanity check vs W0)
#   + D5: BUY on Fridays, up to 5 new stocks each Friday, fast checks (one weekly batch)
#   W0: the original weekly backtest (--freq weekly), for reference
#
# "slow checks" = the 2-night confirmations stretched to 2 weeks (10 sessions), as they are in a
# weekly backtest: Sell=10, Strong Sell=5 sessions. (The BUY confirmation and the not-rated rule compare
# with the previous session, so it stays 1 day in daily runs and 1 week in the weekly run.)
#
#   bash scripts/run_cadence.sh                  # today's rules (20 open), in-sample 5 years
#   SET=e4 bash scripts/run_cadence.sh           # the v2.9.2 recommendation (40 open + swap 0.75)
#   SET="today e4" PERIODS="is oos" bash scripts/run_cadence.sh     # everything (~3-4 h)
#   ONLY="D1 D2" bash scripts/run_cadence.sh     # a subset
#   EXTRA_ARGS="--offline --limit 60" OUT=/tmp/cad bash scripts/run_cadence.sh   # smoke test (synthetic)
#
# Results: cadence/<period>-<set>/<variant>/us/..., then cadence/comparison.{html,csv}.
# Model output for an educational project, not investment advice.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="${OUT:-cadence}"
PY="${PY:-python}"
SETS="${SET:-today}"
PERIODS="${PERIODS:-is}"
ORDER="${ONLY:-W0 D1 D2 D3 D4 D5}"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$PWD/.cache}"

period_args() {
  case "$1" in
    is)  echo "--years 5 --end ${IS_END:-2026-12-30}" ;;
    oos) echo "--start 2017-01-01 --end 2021-12-31" ;;
    *)   echo "unknown period $1" >&2; exit 2 ;;
  esac
}
set_args() {
  case "$1" in
    today) echo "" ;;
    e4)    echo "--rule buy.max_open=40 --rule sell.swap_margin=0.75" ;;
    *)     echo "unknown SET $1 (today | e4)" >&2; exit 2 ;;
  esac
}
FRI=(--rule 'buy.weekdays=[4]')
SLOW=(--rule 'sell.confirm_days={"Sell":10,"Strong Sell":5}')
BATCH=(--rule buy.max_new_per_day=5)

run() {   # run <dir> <freq> <args...>
  local dir="$1" f="$2"; shift 2
  if [ -f "$dir/us/summary.json" ] && [ -z "${FORCE:-}" ]; then echo "== $dir: done already (FORCE=1 to re-run)"; return; fi
  mkdir -p "$(dirname "$dir")"
  echo "== $dir ($f): $*"
  $PY -m quantrating backtest --market us --freq "$f" --no-history "$@" ${EXTRA_ARGS:-} --out "$dir" \
      2>&1 | tee "$dir.log" | grep -E "done in|Signal portfolio|Signals, 1/N|Error|error" || true
}

for p in $PERIODS; do
  for st in $SETS; do
    read -r -a SA <<< "$(set_args "$st")"
    read -r -a PA <<< "$(period_args "$p")"
    base="$OUT/$p-$st"
    for v in $ORDER; do
      case "$v" in
        W0) run "$base/W0" weekly "${PA[@]}" ${SA[@]+"${SA[@]}"} ;;
        D1) run "$base/D1" daily  "${PA[@]}" ${SA[@]+"${SA[@]}"} ;;
        D2) run "$base/D2" daily  "${PA[@]}" ${SA[@]+"${SA[@]}"} "${FRI[@]}" ;;
        D3) run "$base/D3" daily  "${PA[@]}" ${SA[@]+"${SA[@]}"} "${SLOW[@]}" ;;
        D4) run "$base/D4" daily  "${PA[@]}" ${SA[@]+"${SA[@]}"} "${FRI[@]}" "${SLOW[@]}" ;;
        D5) run "$base/D5" daily  "${PA[@]}" ${SA[@]+"${SA[@]}"} "${FRI[@]}" "${BATCH[@]}" ;;
        *)  echo "unknown variant $v" >&2; exit 2 ;;
      esac
    done
  done
done

CMP=(--slots)
case "${EXTRA_ARGS:-}" in *--offline*) CMP+=(--offline) ;; esac
$PY scripts/compare_experiments.py "$OUT" "${CMP[@]}"
$PY scripts/cadence_report.py "$OUT"
