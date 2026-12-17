#!/usr/bin/env bash
set -Eeuo pipefail

BASE="${QWEN_DIR:-$HOME/.local/share/qwen-stack}"
WEB="${QWEN_WEB_DIR:-$BASE/websearch-mcp}"
MODEL="${QWEN_MODEL:-$BASE/models/model.gguf}"
MCP_CONFIG="${QWEN_MCP_CONFIG:-$BASE/config/mcp.json}"

HOST="${LLAMA_HOST:-127.0.0.1}"
PORT="${LLAMA_PORT:-8080}"
SEARCH_URL="${WEBSEARCH_URL:-http://127.0.0.1:8642/mcp}"

LOG_DIR="${QWEN_LOG_DIR:-$BASE/logs}"
WEB_LOG="$LOG_DIR/websearch.log"
LLAMA_LOG="$LOG_DIR/llama-server-qwen.log"

CTX_SIZE="${CTX_SIZE:-32768}"
N_GPU_LAYERS="${N_GPU_LAYERS:-20}"

WEB_PID=""
LLAMA_PID=""
CLEANED=0

stop_group() {
    local pid="$1"
    [[ -z "$pid" ]] && return 0

    kill -TERM -- "-$pid" 2>/dev/null || true

    for i in $(seq 1 5); do
        if ! kill -0 -- "-$pid" 2>/dev/null; then
            break
        fi
        sleep 1
    done

    if kill -0 -- "-$pid" 2>/dev/null; then
        echo "Process group $pid did not stop; sending SIGKILL."
        kill -KILL -- "-$pid" 2>/dev/null || true
    fi

    wait "$pid" 2>/dev/null || true
}

cleanup() {
    [[ "$CLEANED" == "1" ]] && return 0
    CLEANED=1

    echo "Stopping Qwen services..."
    stop_group "$LLAMA_PID"
    stop_group "$WEB_PID"

    LLAMA_PID=""
    WEB_PID=""

    echo "Qwen services stopped."
}

on_signal() {
    local sig="$1"
    trap - EXIT INT TERM
    cleanup

    if [[ "$sig" == "INT" ]]; then
        exit 130
    fi
    exit 143
}

trap cleanup EXIT
trap "on_signal INT" INT
trap "on_signal TERM" TERM

if [[ ! -d "$WEB" ]]; then
    echo "ERROR: Websearch directory not found: $WEB"
    exit 1
fi

if [[ ! -f "$MODEL" ]]; then
    echo "ERROR: Model file not found: $MODEL"
    exit 1
fi

if [[ ! -f "$MCP_CONFIG" ]]; then
    echo "ERROR: MCP configuration not found: $MCP_CONFIG"
    exit 1
fi

command -v llama-server >/dev/null || {
    echo "ERROR: llama-server is not installed or not in PATH."
    exit 1
}

command -v npm >/dev/null || {
    echo "ERROR: npm is not installed or not in PATH."
    exit 1
}

command -v curl >/dev/null || {
    echo "ERROR: curl is not installed or not in PATH."
    exit 1
}

mkdir -p "$LOG_DIR" "$BASE/data/backups"
export GGML_VK_ALLOW_GRAPHICS_QUEUE=1

echo "Starting websearch MCP server..."
cd "$WEB"
setsid npm start >> "$WEB_LOG" 2>&1 &
WEB_PID=$!

echo "Waiting for websearch..."
READY=0

for i in $(seq 1 30); do
    if ! kill -0 "$WEB_PID" 2>/dev/null; then
        echo "ERROR: websearch process stopped."
        tail -n 60 "$WEB_LOG"
        exit 1
    fi

    if curl --max-time 2 -sS -o /dev/null "$SEARCH_URL"; then
        READY=1
        break
    fi

    sleep 1
done

if [[ "$READY" != "1" ]]; then
    echo "ERROR: websearch did not become ready."
    tail -n 60 "$WEB_LOG"
    exit 1
fi

echo "Websearch is ready."
echo "Starting local language model..."

setsid llama-server \
    --model "$MODEL" \
    --jinja \
    --alias "${LLM_MODEL:-qwen}" \
    --host "$HOST" \
    --port "$PORT" \
    --context-shift \
    --ctx-size "$CTX_SIZE" \
    --n-gpu-layers "$N_GPU_LAYERS" \
    --fit off \
    --fit-target 256 \
    --threads "${LLAMA_THREADS:-4}" \
    --threads-batch "${LLAMA_THREADS_BATCH:-4}" \
    --batch-size "${LLAMA_BATCH_SIZE:-256}" \
    --ubatch-size "${LLAMA_UBATCH_SIZE:-128}" \
    --parallel 1 \
    --flash-attn on \
    --cache-type-k q8_0 \
    --cache-type-v q8_0 \
    --n-predict -1 \
    --mcp-servers-config "$MCP_CONFIG" \
    --ui-config "{\"enableMcp\":true}" \
    --log-file "$LLAMA_LOG" \
    --log-verbosity "${LLAMA_LOG_VERBOSITY:-4}" &

LLAMA_PID=$!
wait "$LLAMA_PID"
