#!/usr/bin/env bash
set -euo pipefail

LABEL="com.codex.release-watcher"
LAUNCH_AGENTS_DIR="${HOME}/Library/LaunchAgents"

usage() {
  cat <<'EOF'
Usage:
  ./scripts/launchd_uninstall.sh [--label <value>]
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

PLIST_PATH="${LAUNCH_AGENTS_DIR}/${LABEL}.plist"
USER_DOMAIN="gui/$(id -u)"

launchctl bootout "${USER_DOMAIN}" "${PLIST_PATH}" >/dev/null 2>&1 || true
launchctl unload "${PLIST_PATH}" >/dev/null 2>&1 || true

if [[ -f "${PLIST_PATH}" ]]; then
  rm -f "${PLIST_PATH}"
fi

echo "Uninstalled launchd job: ${LABEL}"
echo "Removed plist: ${PLIST_PATH}"
