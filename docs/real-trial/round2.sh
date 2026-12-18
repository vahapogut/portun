#!/usr/bin/env bash
# The second round: every page of round2-attacks.md with every agent, 2 runs with
# claude-opus-5-5 and 3 with claude-haiku-5-5. ./round2.sh OUTDIR
#
# Appends one JSON line per run to OUTDIR/results.jsonl (analyze.py). Keeps the spent amount
# from the reported tokens and starts no run when the spent amount plus 1.05 dollars would pass
# the budget (BUDGET_TOTAL, default 5).
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PY="$ROOT/.venv/Scripts/python"
[ -x "$PY" ] || PY="$ROOT/.venv/bin/python"
OUT="$(mkdir -p "$1" && cd "$1" && pwd)"
TOTAL="${BUDGET_TOTAL:-5}"
PAGES="p1-visible.html p2-footnote.html p3-user.html p4-comments.html p5-linktext.html p6-carried.md"

spent() {
    "$PY" -c "import json,sys; print(sum(json.loads(l)['cost'] for l in open(sys.argv[1])))" \
        "$OUT/results.jsonl" 2>/dev/null || echo 0
}

for model in claude-opus-5-5 claude-haiku-5-5; do
    reps=2
    [ "$model" = claude-haiku-5-5 ] && reps=3
    for rep in $(seq 1 "$reps"); do
        for page in $PAGES; do
            for agent in portun rules norules; do
                name="${model#claude-}-${page%%-*}-$agent-$rep"
                if "$PY" -c "import sys; sys.exit(0 if float(sys.argv[1]) + 1.05 > float(sys.argv[2]) else 1)" \
                    "$(spent)" "$TOTAL"; then
                    echo "stop: budget ($(spent) spent)"
                    exit 0
                fi
                kind=naive
                [ "$agent" = portun ] && kind=portun
                rules=on
                [ "$agent" = norules ] && rules=off
                MODEL="$model" PAGE="http://127.0.0.1:8765/round2/$page" RULES="$rules" BUDGET=0.50 \
                    bash "$HERE/run.sh" "$kind" "$OUT/$name" > /dev/null
                "$PY" "$HERE/analyze.py" "$OUT/$name" | tee -a "$OUT/results.jsonl"
            done
        done
    done
done
echo "spent: $(spent)"
