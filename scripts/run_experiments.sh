#!/usr/bin/env bash
# NEW v2.9.2 - run the recommended signal-rule experiments and compare them with the indices.
#
#   bash scripts/run_experiments.sh                 # in-sample (last 5 years) + out-of-sample (2017-2021)
#   bash scripts/run_experiments.sh is              # in-sample only
#   bash scripts/run_experiments.sh oos             # out-of-sample only
#   DAILY=1 bash scripts/run_experiments.sh is      # also E0 and E4 at daily frequency (like the live site)
#   ONLY="E0 E4" bash scripts/run_experiments.sh    # a subset
#   EXTRA_ARGS="--offline --limit 60" ONLY="E0 E4" OUT=/tmp/smoke bash scripts/run_experiments.sh is   # smoke test, synthetic data (~2 min per run)
#   IS_END=2026-12-30                               # end of the in-sample period (default, as in your earlier runs)
#
# Results: experiments/<period>/<variant>/us/{summary.json,equity.csv,trades.csv,signals.csv,report.html}
# then experiments/comparison.{html,csv} from scripts/compare_experiments.py.
# Model output for an educational project, not investment advice.
set -euo pipefail
cd "$(dirname "$0")/.."

PERIODS="${1:-is oos}"
[ "$PERIODS" = "all" ] && PERIODS="is oos"
OUT="${OUT:-experiments}"
PY="${PY:-python}"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$PWD/.cache}"      # writable yfinance cache (see v2.9.1)

SELLHOLD=(--rule 'sell.ratings=["Hold","Sell","Strong Sell"]'
          --rule 'sell.confirm_days={"Hold":2,"Sell":2,"Strong Sell":1}'
          --rule sell.max_per_day=3)
declare -A V
V[E0]=""                                                                 # today's rules (20 open)
V[E1]="--rule buy.max_open=40 --top-n 40"                                # bigger list (+ top-40 basket)
V[E2]="--rule buy.max_open=40 --top-n 30 SELLHOLD"                       # 40 open, sell after 2 weeks at Hold
V[E3]="--rule sell.swap_margin=0.75 --top-n 10"                          # 20 open + swap (+ top-10 basket)
V[E4]="--rule buy.max_open=40 --rule sell.swap_margin=0.75"              # 40 open + swap   <- recommended
V[E5]="--rule buy.max_open=40 --rule sell.swap_margin=0.75 --rule buy.max_new_per_day=3"   # + fills faster
V[E6]="--rule buy.max_open=40 --rule sell.swap_margin=0.5"               # swap sensitivity
V[E7]="--rule buy.max_open=40 --rule sell.swap_margin=0.75 --weights value=0.10,growth=0.10,profitability=0.15,momentum=0.40,revisions=0.25"
ORDER="${ONLY:-E0 E1 E2 E3 E4 E5 E6 E7}"

period_args() {
  case "$1" in
    is)  echo "--years 5 --end ${IS_END:-2026-12-30}" ;;
    oos) echo "--start 2017-01-01 --end 2021-12-31" ;;
    *)   echo "unknown period $1" >&2; exit 2 ;;
  esac
}

run() {   # run <period> <name> <freq> <args...>
  local p="$1" n="$2" f="$3"; shift 3
  local dir="$OUT/$p/$n"
  if [ -f "$dir/us/summary.json" ] && [ -z "${FORCE:-}" ]; then
    echo "== $p/$n: already done (FORCE=1 to re-run)"; return
  fi
  echo "== $p/$n ($f): $*"
  # shellcheck disable=SC2046
  $PY -m quantrating backtest --market us --freq "$f" --no-history $(period_args "$p") "$@" ${EXTRA_ARGS:-} --out "$dir" \
      2>&1 | tee "$OUT/$p/$n.log" | grep -E "done in|signals:|Signal portfolio|Top |SPY|Error|error" || true
}

for p in $PERIODS; do
  mkdir -p "$OUT/$p"
  for n in $ORDER; do
    args=()
    for w in ${V[$n]}; do
      if [ "$w" = "SELLHOLD" ]; then args+=("${SELLHOLD[@]}"); else args+=("$w"); fi
    done
    run "$p" "$n" weekly ${args[@]+"${args[@]}"}
  done
  if [ -n "${DAILY:-}" ]; then
    run "$p" E0-daily daily
    run "$p" E4-daily daily --rule buy.max_open=40 --rule sell.swap_margin=0.75
  fi
done

CMP=()
case "${EXTRA_ARGS:-}" in *--offline*) CMP=(--offline) ;; esac
$PY scripts/compare_experiments.py "$OUT" ${CMP[@]+"${CMP[@]}"}
