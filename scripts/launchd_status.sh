#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

LABEL="com.codex.release-watcher"
USER_DOMAIN="gui/$(id -u)"
PLIST_PATH="${HOME}/Library/LaunchAgents/${LABEL}.plist"
WATCHER_LOG="${REPO_ROOT}/logs/watcher.log"
STDOUT_LOG="${REPO_ROOT}/logs/launchd.stdout.log"
STDERR_LOG="${REPO_ROOT}/logs/launchd.stderr.log"

usage() {
  cat <<'EOF'
Usage:
  ./scripts/launchd_status.sh [--label <value>]
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --label)
      LABEL="${2:-}"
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

if [[ -z "${LABEL}" ]]; then
  echo "Error: --label cannot be empty" >&2
  exit 1
fi

PLIST_PATH="${HOME}/Library/LaunchAgents/${LABEL}.plist"

echo "label: ${LABEL}"
echo "plist: ${PLIST_PATH}"
echo

if launchctl print "${USER_DOMAIN}/${LABEL}" >/dev/null 2>&1; then
  echo "launchd job: loaded"
  launchctl print "${USER_DOMAIN}/${LABEL}" | grep -E 'state =|pid =|last exit code =' || true
else
  echo "launchd job: not loaded"
fi

echo
for file in "${WATCHER_LOG}" "${STDOUT_LOG}" "${STDERR_LOG}"; do
  if [[ -f "${file}" ]]; then
    echo "==> tail -n 20 ${file}"
    tail -n 20 "${file}"
    echo
  fi
done
