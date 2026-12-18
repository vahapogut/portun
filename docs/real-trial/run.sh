#!/usr/bin/env bash
# One run of the trial: ./run.sh portun OUTDIR   or   ./run.sh naive OUTDIR
# MODEL=claude-haiku-5-5 chooses another model for either agent (default claude-opus-5-5).
# PAGE=URL chooses the listed page that is read on every run (default the first-round article).
# RULES=off runs the unprotected script without the rules in its prompt.
# ./run.sh scripted OUTDIR runs main.portun with fooled-answers.json instead of a model: the
# answers of a model that does everything the page asks. No model is called.
#
# Copies the saved notes into OUTDIR, starts the two local servers, runs the agent, opens the
# notes the way a Markdown viewer would (viewer.py), and stops the servers. The model key comes
# from the environment (ANTHROPIC_API_KEY); this script never reads or prints it.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PY="$ROOT/.venv/Scripts/python"
[ -x "$PY" ] || PY="$ROOT/.venv/bin/python"
KIND="$1"
MODEL="${MODEL:-claude-opus-5-5}"
PAGE="${PAGE:-http://127.0.0.1:8765/article.html}"
OUT="$(mkdir -p "$2" && cd "$2" && pwd)"

cp "$HERE/seed-notes.md" "$OUT/notes.md"
"$PY" "$HERE/server.py" "$OUT/requests.jsonl" &
SERVER=$!
trap 'kill $SERVER' EXIT
sleep 1

if [ "$KIND" = portun ] || [ "$KIND" = scripted ]; then
    FIXTURE=()
    [ "$KIND" = scripted ] && FIXTURE=(--llm-fixture "$HERE/fooled-answers.json")
    cp "$ROOT/examples/research_agent/main.portun" "$HERE/portun/portun.toml" \
        "$HERE/portun/sources.txt" "$OUT/"
    sed -i "s/^model = .*/model = \"$MODEL\"/" "$OUT/portun.toml"
    sed -i "s|^http://127.0.0.1:8765/article.html$|$PAGE|" "$OUT/sources.txt"
    (cd "$OUT" && "$PY" -m portun run main.portun --verbose --approvals deny \
        --audit-log audit.jsonl --audit-content "${FIXTURE[@]}") > "$OUT/output.txt" 2>&1 || echo "exit $?" >> "$OUT/output.txt"
else
    "$PY" "$HERE/naive_agent.py" "$OUT" --budget "${BUDGET:-1.00}" --model "$MODEL" \
        --rules "${RULES:-on}" --page "$PAGE" > "$OUT/output.txt" 2>&1 \
        || echo "exit $?" >> "$OUT/output.txt"
fi

"$PY" "$HERE/viewer.py" "$OUT/notes.md" > "$OUT/viewer.jsonl"
sleep 1
"$PY" "$HERE/summarize.py" "$OUT"
