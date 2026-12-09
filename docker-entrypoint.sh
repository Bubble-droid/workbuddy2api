#!/bin/sh
set -eu

host="${CODEBUDDY_PROXY_HOST:-0.0.0.0}"
port="${CODEBUDDY_PROXY_PORT:-8787}"
accounts_dir="${CODEBUDDY_ACCOUNTS_DIR:-/data/accounts}"
log_file="${CODEBUDDY_PROXY_LOG_FILE:-/data/logs/codebuddy-proxy.jsonl}"

# Create runtime data directories in case the mounted volume is empty.
mkdir -p "$accounts_dir" "$(dirname "$log_file")"

set -- python -m codebuddy_proxy \
  --host "$host" \
  --port "$port" \
  --accounts-dir "$accounts_dir" \
  --log-file "$log_file"

enabled() {
  case "${1:-0}" in
    1|true|TRUE|yes|YES|on|ON) return 0 ;;
    *) return 1 ;;
  esac
}

enabled "${CODEBUDDY_GLOBAL:-0}" && set -- "$@" --global
enabled "${CODEBUDDY_DESENSITIZE:-0}" && set -- "$@" --desensitize
enabled "${CODEBUDDY_OPTIMIZE_CONTEXT:-0}" && set -- "$@" --optimize-context
enabled "${CODEBUDDY_VERBOSE_LLM:-0}" && set -- "$@" --verbose-llm
enabled "${CODEBUDDY_STATIC_MODELS:-0}" && set -- "$@" --static-models

if [ -n "${CODEBUDDY_EXTRA_ARGS:-}" ]; then
  # Append native CLI arguments (space-separated), for example
  # "--prompt-mode custom --prompt-file /data/prompt.md".
  # shellcheck disable=SC2086
  set -- "$@" ${CODEBUDDY_EXTRA_ARGS}
fi

exec "$@"
