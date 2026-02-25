#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

LABEL="com.codex.release-watcher"
START_INTERVAL=3600
PYTHON_BIN="$(command -v python3 || true)"
CONFIG_PATH="${REPO_ROOT}/config.json"
WATCHER_PATH="${REPO_ROOT}/watcher.py"
TEMPLATE_PATH="${SCRIPT_DIR}/launchd.plist.template"
LAUNCH_AGENTS_DIR="${HOME}/Library/LaunchAgents"
LOG_DIR="${REPO_ROOT}/logs"

usage() {
  cat <<'EOF'
Usage:
  ./scripts/launchd_install.sh [options]

Options:
  --label <value>       launchd label (default: com.codex.release-watcher)
  --interval <seconds>  run interval seconds (default: 3600)
  --python <path>       python executable path (default: auto-detect python3)
  --config <path>       config file path (default: ./config.json)
  -h, --help            show help
EOF
}

escape_sed_replacement() {
  printf '%s' "$1" | sed -e 's/[&|]/\\&/g'
}

to_abs_path() {
  local input="$1"
  if [[ "${input}" = /* ]]; then
    printf '%s\n' "${input}"
    return
  fi
  printf '%s\n' "${REPO_ROOT}/${input}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --label)
      LABEL="${2:-}"
      shift 2
      ;;
    --interval)
      START_INTERVAL="${2:-}"
      shift 2
      ;;
    --python)
      PYTHON_BIN="${2:-}"
      shift 2
      ;;
    --config)
      CONFIG_PATH="${2:-}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage
      exit 1
      ;;
  esac
done

CONFIG_PATH="$(to_abs_path "${CONFIG_PATH}")"

if [[ -z "${LABEL}" ]]; then
  echo "Error: --label cannot be empty" >&2
  exit 1
fi

if ! [[ "${START_INTERVAL}" =~ ^[0-9]+$ ]] || (( START_INTERVAL < 60 )); then
  echo "Error: --interval must be an integer >= 60" >&2
  exit 1
fi

if [[ -z "${PYTHON_BIN}" ]] || [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "Error: python executable not found or not executable: ${PYTHON_BIN}" >&2
  exit 1
fi

if [[ ! -f "${WATCHER_PATH}" ]]; then
  echo "Error: watcher.py not found at ${WATCHER_PATH}" >&2
  exit 1
fi

if [[ ! -f "${CONFIG_PATH}" ]]; then
  echo "Error: config file not found at ${CONFIG_PATH}" >&2
  exit 1
fi

if [[ ! -f "${TEMPLATE_PATH}" ]]; then
  echo "Error: template file not found at ${TEMPLATE_PATH}" >&2
  exit 1
fi

mkdir -p "${LAUNCH_AGENTS_DIR}" "${LOG_DIR}"

PLIST_PATH="${LAUNCH_AGENTS_DIR}/${LABEL}.plist"
STDOUT_PATH="${LOG_DIR}/launchd.stdout.log"
STDERR_PATH="${LOG_DIR}/launchd.stderr.log"
USER_DOMAIN="gui/$(id -u)"

tmp_plist="$(mktemp "${TMPDIR:-/tmp}/launchd.${LABEL}.XXXXXX.plist")"
trap 'rm -f "${tmp_plist}"' EXIT

sed \
  -e "s|__LABEL__|$(escape_sed_replacement "${LABEL}")|g" \
  -e "s|__PYTHON__|$(escape_sed_replacement "${PYTHON_BIN}")|g" \
  -e "s|__WATCHER__|$(escape_sed_replacement "${WATCHER_PATH}")|g" \
  -e "s|__CONFIG__|$(escape_sed_replacement "${CONFIG_PATH}")|g" \
  -e "s|__WORKDIR__|$(escape_sed_replacement "${REPO_ROOT}")|g" \
  -e "s|__START_INTERVAL__|$(escape_sed_replacement "${START_INTERVAL}")|g" \
  -e "s|__STDOUT__|$(escape_sed_replacement "${STDOUT_PATH}")|g" \
  -e "s|__STDERR__|$(escape_sed_replacement "${STDERR_PATH}")|g" \
  "${TEMPLATE_PATH}" > "${tmp_plist}"

cp "${tmp_plist}" "${PLIST_PATH}"

# Unload previous job if needed, then load the new plist.
launchctl bootout "${USER_DOMAIN}" "${PLIST_PATH}" >/dev/null 2>&1 || true

if ! launchctl bootstrap "${USER_DOMAIN}" "${PLIST_PATH}" >/dev/null 2>&1; then
  launchctl load "${PLIST_PATH}"
fi

launchctl kickstart -k "${USER_DOMAIN}/${LABEL}" >/dev/null 2>&1 || true

echo "Installed launchd job."
echo "label: ${LABEL}"
echo "plist: ${PLIST_PATH}"
echo "interval_seconds: ${START_INTERVAL}"
echo "config: ${CONFIG_PATH}"
echo "Use ./scripts/launchd_status.sh --label ${LABEL} to inspect status."
