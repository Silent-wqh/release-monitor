#!/usr/bin/env python3
"""codex_release_watcher: check GitHub releases and send Bark notifications."""

from __future__ import annotations

import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import socket
import ssl
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib import error, parse, request

EXIT_SUCCESS = 0
EXIT_CONFIG_ERROR = 2
EXIT_NETWORK_ERROR = 3
EXIT_GITHUB_ERROR = 4
EXIT_BARK_ERROR = 5
EXIT_STATE_ERROR = 6

DEFAULT_CONFIG_PATH = "config.json"
DEFAULT_GITHUB_API_BASE = "https://api.github.com"
DEFAULT_MIN_RETRY_HOURS = 3
DEFAULT_MAX_RETRY_ATTEMPTS = 8
DEFAULT_TIMEOUT_SECONDS = 10
DEFAULT_LOG_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_LOG_BACKUP_COUNT = 3
USER_AGENT = "codex-release-watcher/1.0"


class ConfigError(Exception):
    pass


class StateError(Exception):
    pass


class NetworkError(Exception):
    pass


class GitHubApiError(Exception):
    pass


class BarkPushError(Exception):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_iso8601(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso8601(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    candidate = value
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(candidate)
    except ValueError:
        return None


def normalize_tag(tag: Any) -> str:
    text = str(tag or "").strip()
    if text[:1].lower() == "v":
        return text[1:]
    return text


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Watch GitHub releases and notify via Bark")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Path to config JSON")
    parser.add_argument("--check", action="store_true", help="Run a normal check (default)")
    parser.add_argument("--dry-run", action="store_true", help="Do not notify or write state")
    parser.add_argument("--force-notify", action="store_true", help="Force notify current latest release")
    parser.add_argument(
        "--print-latest",
        action="store_true",
        help="Print latest release info only (no state write, no notification)",
    )
    parser.add_argument("--verbose", action="store_true", help="Print logs to stderr")
    return parser.parse_args(argv)


def require_str(raw: Dict[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"Missing or invalid config field: {key}")
    return value.strip()


def optional_bool(raw: Dict[str, Any], key: str, default: bool) -> bool:
    value = raw.get(key, default)
    if isinstance(value, bool):
        return value
    raise ConfigError(f"Config field must be boolean: {key}")


def optional_int(raw: Dict[str, Any], key: str, default: int, minimum: int = 0) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"Config field must be integer: {key}")
    if value < minimum:
        raise ConfigError(f"Config field must be >= {minimum}: {key}")
    return value


def resolve_path(raw_path: str, config_dir: Path) -> Path:
    expanded = Path(os.path.expanduser(raw_path))
    if expanded.is_absolute():
        return expanded
    return (config_dir / expanded).resolve()


def infer_bark_key(push_url: str) -> str:
    parsed = parse.urlsplit(push_url)
    segments = [segment for segment in parsed.path.split("/") if segment]
    return segments[-1] if segments else ""


def mask_push_url(push_url: str) -> str:
    parsed = parse.urlsplit(push_url)
    segments = [segment for segment in parsed.path.split("/") if segment]
    if segments:
        segments[-1] = "***"
    masked_path = "/" + "/".join(segments) if segments else ""
    return parse.urlunsplit((parsed.scheme, parsed.netloc, masked_path, "", ""))


def sanitize_secret(text: str, secret: str) -> str:
    if not secret:
        return text
    return text.replace(secret, "***")


def load_config(config_path_value: str) -> Dict[str, Any]:
    config_path = Path(os.path.expanduser(config_path_value)).resolve()
    if not config_path.exists():
        raise ConfigError(f"Config file not found: {config_path}")

    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Invalid JSON config: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"Cannot read config file: {exc}") from exc

    if not isinstance(raw, dict):
        raise ConfigError("Config must be a JSON object")

    config_dir = config_path.parent

    repo_owner = require_str(raw, "repo_owner")
    repo_name = require_str(raw, "repo_name")
    github_api_base = str(raw.get("github_api_base", DEFAULT_GITHUB_API_BASE)).strip()
    if not github_api_base:
        raise ConfigError("github_api_base cannot be empty")

    bark_push_url = str(raw.get("bark_push_url", "")).strip()
    bark_key = ""
    if bark_push_url:
        bark_push_url = bark_push_url.rstrip("/")
        bark_key = infer_bark_key(bark_push_url)
    else:
        bark_base_url = require_str(raw, "bark_base_url")
        bark_key = require_str(raw, "bark_key")
        bark_push_url = f"{bark_base_url.rstrip('/')}/{parse.quote(bark_key, safe='')}"

    state_path = resolve_path(require_str(raw, "state_path"), config_dir)
    log_path = resolve_path(require_str(raw, "log_path"), config_dir)

    state_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    github_token = str(raw.get("github_token", "")).strip() or os.environ.get("GITHUB_TOKEN", "").strip()

    return {
        "config_path": config_path,
        "repo_owner": repo_owner,
        "repo_name": repo_name,
        "github_api_base": github_api_base.rstrip("/"),
        "check_prerelease": optional_bool(raw, "check_prerelease", False),
        "check_draft": optional_bool(raw, "check_draft", False),
        "bark_push_url": bark_push_url,
        "bark_key": bark_key,
        "notify_sound": str(raw.get("notify_sound", "")).strip(),
        "notify_group": str(raw.get("notify_group", "")).strip(),
        "state_path": state_path,
        "log_path": log_path,
        "min_retry_interval_hours": optional_int(raw, "min_retry_interval_hours", DEFAULT_MIN_RETRY_HOURS, 1),
        "max_retry_attempts_per_tag": optional_int(
            raw,
            "max_retry_attempts_per_tag",
            DEFAULT_MAX_RETRY_ATTEMPTS,
            1,
        ),
        "http_timeout_seconds": optional_int(raw, "http_timeout_seconds", DEFAULT_TIMEOUT_SECONDS, 1),
        "log_max_bytes": optional_int(raw, "log_max_bytes", DEFAULT_LOG_MAX_BYTES, 1024),
        "log_backup_count": optional_int(raw, "log_backup_count", DEFAULT_LOG_BACKUP_COUNT, 1),
        "github_token": github_token,
    }


def setup_logger(config: Dict[str, Any], verbose: bool) -> logging.Logger:
    logger = logging.getLogger("codex_release_watcher")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()

    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")

    file_handler = RotatingFileHandler(
        config["log_path"],
        maxBytes=config["log_max_bytes"],
        backupCount=config["log_backup_count"],
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    if verbose:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setLevel(logging.DEBUG)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    return logger


def load_state(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StateError(f"Invalid JSON state file: {exc}") from exc
    except OSError as exc:
        raise StateError(f"Cannot read state file: {exc}") from exc

    if not isinstance(raw, dict):
        raise StateError("State file must contain a JSON object")
    return raw


def save_state_atomic(path: Path, state: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2, sort_keys=True, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except OSError as exc:
        raise StateError(f"Failed to write state file atomically: {exc}") from exc
    finally:
        if os.path.exists(temp_name):
            try:
                os.remove(temp_name)
            except OSError:
                pass


def mark_success(state: Dict[str, Any], timestamp: str) -> None:
    state["last_checked_at"] = timestamp
    state["last_result"] = "success"
    state["last_error"] = ""


def mark_failure(state: Dict[str, Any], timestamp: str, message: str) -> None:
    state["last_checked_at"] = timestamp
    state["last_result"] = "fail"
    state["last_error"] = message


def update_cache_metadata(state: Dict[str, Any], etag: Optional[str], last_modified: Optional[str]) -> None:
    if etag:
        state["etag"] = etag
    if last_modified:
        state["last_modified"] = last_modified


def fetch_releases(
    config: Dict[str, Any],
    state: Dict[str, Any],
    use_cache_headers: bool,
) -> Tuple[str, List[Dict[str, Any]], Optional[str], Optional[str]]:
    endpoint = (
        f"{config['github_api_base']}/repos/"
        f"{parse.quote(config['repo_owner'])}/{parse.quote(config['repo_name'])}/releases?per_page=20"
    )

    headers: Dict[str, str] = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
    }

    if config["github_token"]:
        headers["Authorization"] = f"Bearer {config['github_token']}"

    if use_cache_headers:
        etag = state.get("etag")
        last_modified = state.get("last_modified")
        if isinstance(etag, str) and etag:
            headers["If-None-Match"] = etag
        if isinstance(last_modified, str) and last_modified:
            headers["If-Modified-Since"] = last_modified

    req = request.Request(endpoint, headers=headers, method="GET")

    try:
        with request.urlopen(req, timeout=config["http_timeout_seconds"]) as response:
            body = response.read()
            payload = json.loads(body.decode("utf-8"))
            if not isinstance(payload, list):
                raise GitHubApiError("GitHub response is not a release list")
            return (
                "ok",
                payload,
                response.headers.get("ETag"),
                response.headers.get("Last-Modified"),
            )
    except error.HTTPError as exc:
        if exc.code == 304:
            return (
                "not_modified",
                [],
                exc.headers.get("ETag"),
                exc.headers.get("Last-Modified"),
            )

        detail = ""
        try:
            raw = exc.read()
            if raw:
                detail = raw.decode("utf-8", errors="replace").strip().replace("\n", " ")
        except Exception:
            detail = ""
        detail_suffix = f"; body={detail[:200]}" if detail else ""
        raise GitHubApiError(f"GitHub API returned HTTP {exc.code}{detail_suffix}") from exc
    except (error.URLError, socket.timeout, TimeoutError, ssl.SSLError) as exc:
        raise NetworkError(f"Network error when requesting GitHub: {exc}") from exc


def select_latest_release(
    releases: List[Dict[str, Any]],
    include_prerelease: bool,
    include_draft: bool,
) -> Optional[Dict[str, Any]]:
    for release in releases:
        if not isinstance(release, dict):
            continue
        if not include_draft and bool(release.get("draft")):
            continue
        if not include_prerelease and bool(release.get("prerelease")):
            continue
        return release
    return None


def extract_release_info(release: Dict[str, Any]) -> Dict[str, str]:
    tag_name = str(release.get("tag_name", "")).strip()
    html_url = str(release.get("html_url", "")).strip()
    published_at = str(release.get("published_at", "")).strip()
    name = str(release.get("name", "")).strip()

    if not tag_name:
        raise GitHubApiError("GitHub release payload missing tag_name")
    if not html_url:
        raise GitHubApiError("GitHub release payload missing html_url")

    return {
        "tag_name": tag_name,
        "html_url": html_url,
        "published_at": published_at,
        "name": name,
    }


def set_pending(state: Dict[str, Any], release: Dict[str, str], timestamp: str, keep_retry_metadata: bool) -> None:
    existing_pending = normalize_tag(state.get("pending_tag"))
    incoming_pending = normalize_tag(release["tag_name"])

    if keep_retry_metadata and existing_pending == incoming_pending:
        first_seen = state.get("pending_first_seen_at") or timestamp
        attempt_count = int(state.get("pending_attempt_count") or 0)
        last_attempt = state.get("pending_last_notify_attempt_at")
    else:
        first_seen = timestamp
        attempt_count = 0
        last_attempt = None

    state["pending_tag"] = release["tag_name"]
    state["pending_published_at"] = release.get("published_at", "")
    state["pending_release_url"] = release.get("html_url", "")
    state["pending_release_name"] = release.get("name", "")
    state["pending_first_seen_at"] = first_seen
    state["pending_attempt_count"] = attempt_count
    state["pending_last_notify_attempt_at"] = last_attempt


def clear_pending(state: Dict[str, Any]) -> None:
    for key in [
        "pending_tag",
        "pending_published_at",
        "pending_release_url",
        "pending_release_name",
        "pending_first_seen_at",
        "pending_attempt_count",
        "pending_last_notify_attempt_at",
    ]:
        state.pop(key, None)


def should_attempt_retry(
    state: Dict[str, Any],
    now: datetime,
    min_retry_hours: int,
    max_attempts: int,
) -> Tuple[bool, str]:
    attempts = int(state.get("pending_attempt_count") or 0)
    if attempts >= max_attempts:
        return False, "max_attempts_reached"

    last_attempt = parse_iso8601(state.get("pending_last_notify_attempt_at"))
    if last_attempt is None:
        return True, "ready"

    if now - last_attempt < timedelta(hours=min_retry_hours):
        return False, "retry_backoff"

    return True, "ready"


def build_notification(release: Dict[str, str]) -> Tuple[str, str, str]:
    tag = release["tag_name"]
    published_at = release.get("published_at", "") or "unknown"
    name = release.get("name", "")
    target_url = release["html_url"]

    title = f"codex cli update: {tag}"
    parts = [f"Published: {published_at}"]
    if name:
        parts.append(f"Title: {name}")
    parts.append(f"URL: {target_url}")
    body = " | ".join(parts)
    return title, body, target_url


def build_bark_url(config: Dict[str, Any], title: str, body: str, target_url: str) -> str:
    base = config["bark_push_url"].rstrip("/")
    path = f"{parse.quote(title, safe='')}/{parse.quote(body, safe='')}"
    query: Dict[str, str] = {"url": target_url}

    if config["notify_group"]:
        query["group"] = config["notify_group"]
    if config["notify_sound"]:
        query["sound"] = config["notify_sound"]

    return f"{base}/{path}?{parse.urlencode(query, quote_via=parse.quote)}"


def send_bark(config: Dict[str, Any], title: str, body: str, target_url: str) -> None:
    bark_url = build_bark_url(config, title, body, target_url)
    req = request.Request(bark_url, headers={"User-Agent": USER_AGENT}, method="GET")
    context = ssl.create_default_context()

    try:
        with request.urlopen(req, timeout=config["http_timeout_seconds"], context=context) as response:
            response_text = response.read().decode("utf-8", errors="replace")
            if response.status < 200 or response.status >= 300:
                raise BarkPushError(f"Bark returned unexpected HTTP status: {response.status}")

            if response_text:
                try:
                    payload = json.loads(response_text)
                except json.JSONDecodeError:
                    return
                if isinstance(payload, dict):
                    code = payload.get("code")
                    if code not in (None, 200):
                        message = str(payload.get("message", "unknown bark error"))
                        raise BarkPushError(f"Bark API rejected request: code={code}, message={message}")
    except error.HTTPError as exc:
        detail = ""
        try:
            raw = exc.read()
            if raw:
                detail = raw.decode("utf-8", errors="replace").strip().replace("\n", " ")
        except Exception:
            detail = ""
        detail_suffix = f"; body={detail[:200]}" if detail else ""
        raise BarkPushError(f"Bark returned HTTP {exc.code}{detail_suffix}") from exc
    except (error.URLError, socket.timeout, TimeoutError, ssl.SSLError) as exc:
        raise BarkPushError(f"Network error when sending Bark push: {exc}") from exc


def persist_state(path: Path, state: Dict[str, Any]) -> None:
    save_state_atomic(path, state)


def process_pending_notification(
    args: argparse.Namespace,
    config: Dict[str, Any],
    state: Dict[str, Any],
    started_at: datetime,
    started_at_iso: str,
    etag: Optional[str],
    last_modified: Optional[str],
    logger: logging.Logger,
    notify_reason: str,
) -> int:
    pending_release = {
        "tag_name": str(state.get("pending_tag", "")),
        "published_at": str(state.get("pending_published_at", "")),
        "name": str(state.get("pending_release_name", "")),
        "html_url": str(state.get("pending_release_url", "")),
    }

    if not pending_release["tag_name"] or not pending_release["html_url"]:
        message = "pending release data is incomplete"
        logger.error("%s", message)
        if not args.dry_run:
            mark_failure(state, started_at_iso, message)
            try:
                persist_state(config["state_path"], state)
            except StateError as exc:
                logger.error("%s", sanitize_secret(str(exc), config["bark_key"]))
                return EXIT_STATE_ERROR
        return EXIT_GITHUB_ERROR

    can_retry, retry_reason = should_attempt_retry(
        state,
        now=started_at,
        min_retry_hours=config["min_retry_interval_hours"],
        max_attempts=config["max_retry_attempts_per_tag"],
    )

    if args.force_notify:
        can_retry = True
        retry_reason = "force_notify"

    title, body, target_url = build_notification(pending_release)

    if args.dry_run:
        print(
            json.dumps(
                {
                    "action": "would_notify" if can_retry else "notify_deferred",
                    "notify_reason": notify_reason,
                    "retry_reason": retry_reason,
                    "title": title,
                    "body": body,
                    "target_url": target_url,
                    "bark_endpoint": mask_push_url(config["bark_push_url"]),
                    "attempt_count": int(state.get("pending_attempt_count") or 0),
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return EXIT_SUCCESS

    if not can_retry:
        update_cache_metadata(state, etag, last_modified)
        mark_success(state, started_at_iso)
        try:
            persist_state(config["state_path"], state)
        except StateError as exc:
            logger.error("%s", sanitize_secret(str(exc), config["bark_key"]))
            return EXIT_STATE_ERROR

        logger.info(
            "notification deferred tag=%s reason=%s attempts=%s",
            pending_release["tag_name"],
            retry_reason,
            state.get("pending_attempt_count", 0),
        )
        return EXIT_SUCCESS

    attempts = int(state.get("pending_attempt_count") or 0)
    state["pending_attempt_count"] = attempts + 1
    state["pending_last_notify_attempt_at"] = started_at_iso

    try:
        send_bark(config, title, body, target_url)
    except BarkPushError as exc:
        message = sanitize_secret(str(exc), config["bark_key"])
        update_cache_metadata(state, etag, last_modified)
        mark_failure(state, started_at_iso, message)
        try:
            persist_state(config["state_path"], state)
        except StateError as save_exc:
            logger.error("%s", sanitize_secret(str(save_exc), config["bark_key"]))
            return EXIT_STATE_ERROR

        logger.error(
            "bark push failed endpoint=%s tag=%s error=%s",
            mask_push_url(config["bark_push_url"]),
            pending_release["tag_name"],
            message,
        )
        return EXIT_BARK_ERROR

    state["last_seen_tag"] = pending_release["tag_name"]
    state["last_seen_published_at"] = pending_release.get("published_at", "")
    clear_pending(state)
    update_cache_metadata(state, etag, last_modified)
    mark_success(state, started_at_iso)

    try:
        persist_state(config["state_path"], state)
    except StateError as exc:
        logger.error("%s", sanitize_secret(str(exc), config["bark_key"]))
        return EXIT_STATE_ERROR

    logger.info("notification sent tag=%s endpoint=%s", pending_release["tag_name"], mask_push_url(config["bark_push_url"]))
    return EXIT_SUCCESS


def run(args: argparse.Namespace, config: Dict[str, Any], logger: logging.Logger) -> int:
    started_at = utc_now()
    started_at_iso = to_iso8601(started_at)
    state: Dict[str, Any]

    logger.info(
        "run started repo=%s/%s mode=%s",
        config["repo_owner"],
        config["repo_name"],
        "print-latest" if args.print_latest else ("dry-run" if args.dry_run else "check"),
    )

    try:
        state = load_state(config["state_path"])
    except StateError as exc:
        logger.error("%s", sanitize_secret(str(exc), config["bark_key"]))
        return EXIT_STATE_ERROR

    use_cache_headers = not args.print_latest and not args.force_notify

    try:
        status, releases, etag, last_modified = fetch_releases(config, state, use_cache_headers=use_cache_headers)
    except NetworkError as exc:
        message = sanitize_secret(str(exc), config["bark_key"])
        logger.error("%s", message)
        if not args.print_latest and not args.dry_run:
            mark_failure(state, started_at_iso, message)
            try:
                persist_state(config["state_path"], state)
            except StateError as save_exc:
                logger.error("%s", sanitize_secret(str(save_exc), config["bark_key"]))
                return EXIT_STATE_ERROR
        return EXIT_NETWORK_ERROR
    except GitHubApiError as exc:
        message = sanitize_secret(str(exc), config["bark_key"])
        logger.error("%s", message)
        if not args.print_latest and not args.dry_run:
            mark_failure(state, started_at_iso, message)
            try:
                persist_state(config["state_path"], state)
            except StateError as save_exc:
                logger.error("%s", sanitize_secret(str(save_exc), config["bark_key"]))
                return EXIT_STATE_ERROR
        return EXIT_GITHUB_ERROR

    if status == "not_modified":
        logger.info("github returned 304 not modified")
        if args.print_latest:
            print(json.dumps({"status": "not_modified"}, indent=2, ensure_ascii=False))
            return EXIT_SUCCESS

        if str(state.get("pending_tag", "")).strip():
            return process_pending_notification(
                args=args,
                config=config,
                state=state,
                started_at=started_at,
                started_at_iso=started_at_iso,
                etag=etag,
                last_modified=last_modified,
                logger=logger,
                notify_reason="pending_retry_304",
            )
        if args.dry_run:
            print(json.dumps({"action": "not_modified"}, indent=2, ensure_ascii=False))
            return EXIT_SUCCESS

        update_cache_metadata(state, etag, last_modified)
        mark_success(state, started_at_iso)
        try:
            persist_state(config["state_path"], state)
        except StateError as exc:
            logger.error("%s", sanitize_secret(str(exc), config["bark_key"]))
            return EXIT_STATE_ERROR
        return EXIT_SUCCESS

    release = select_latest_release(
        releases,
        include_prerelease=config["check_prerelease"],
        include_draft=config["check_draft"],
    )

    if release is None:
        logger.info("no release matched filters")
        if args.print_latest:
            print(json.dumps({"status": "ok", "release": None}, indent=2, ensure_ascii=False))
            return EXIT_SUCCESS
        if str(state.get("pending_tag", "")).strip():
            return process_pending_notification(
                args=args,
                config=config,
                state=state,
                started_at=started_at,
                started_at_iso=started_at_iso,
                etag=etag,
                last_modified=last_modified,
                logger=logger,
                notify_reason="pending_retry_no_latest",
            )
        if args.dry_run:
            print(json.dumps({"action": "no_release_after_filter"}, indent=2, ensure_ascii=False))
            return EXIT_SUCCESS

        update_cache_metadata(state, etag, last_modified)
        mark_success(state, started_at_iso)
        try:
            persist_state(config["state_path"], state)
        except StateError as exc:
            logger.error("%s", sanitize_secret(str(exc), config["bark_key"]))
            return EXIT_STATE_ERROR
        return EXIT_SUCCESS

    try:
        release_info = extract_release_info(release)
    except GitHubApiError as exc:
        message = sanitize_secret(str(exc), config["bark_key"])
        logger.error("%s", message)
        if not args.print_latest and not args.dry_run:
            mark_failure(state, started_at_iso, message)
            try:
                persist_state(config["state_path"], state)
            except StateError as save_exc:
                logger.error("%s", sanitize_secret(str(save_exc), config["bark_key"]))
                return EXIT_STATE_ERROR
        return EXIT_GITHUB_ERROR

    if args.print_latest:
        print(json.dumps(release_info, indent=2, ensure_ascii=False))
        return EXIT_SUCCESS

    last_seen_tag = str(state.get("last_seen_tag", "")).strip()
    pending_tag = str(state.get("pending_tag", "")).strip()
    latest_norm = normalize_tag(release_info["tag_name"])
    notify_reason = ""

    if args.force_notify:
        set_pending(state, release_info, started_at_iso, keep_retry_metadata=False)
        notify_reason = "force_notify"
    elif pending_tag:
        if normalize_tag(pending_tag) != latest_norm:
            logger.info("pending tag %s superseded by latest tag %s", pending_tag, release_info["tag_name"])
            set_pending(state, release_info, started_at_iso, keep_retry_metadata=False)
            notify_reason = "pending_superseded"
        else:
            set_pending(state, release_info, started_at_iso, keep_retry_metadata=True)
            notify_reason = "pending_retry"
    elif not last_seen_tag:
        if args.dry_run:
            print(
                json.dumps(
                    {
                        "action": "bootstrap",
                        "latest_tag": release_info["tag_name"],
                        "note": "first run would seed last_seen_tag without notification",
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return EXIT_SUCCESS

        state["last_seen_tag"] = release_info["tag_name"]
        state["last_seen_published_at"] = release_info.get("published_at", "")
        update_cache_metadata(state, etag, last_modified)
        mark_success(state, started_at_iso)
        try:
            persist_state(config["state_path"], state)
        except StateError as exc:
            logger.error("%s", sanitize_secret(str(exc), config["bark_key"]))
            return EXIT_STATE_ERROR

        logger.info(
            "first run initialized last_seen_tag=%s (no notification; use --force-notify to send)",
            release_info["tag_name"],
        )
        return EXIT_SUCCESS
    elif normalize_tag(last_seen_tag) != latest_norm:
        set_pending(state, release_info, started_at_iso, keep_retry_metadata=False)
        notify_reason = "new_release"
    else:
        if args.dry_run:
            print(
                json.dumps(
                    {
                        "action": "up_to_date",
                        "latest_tag": release_info["tag_name"],
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return EXIT_SUCCESS

        update_cache_metadata(state, etag, last_modified)
        mark_success(state, started_at_iso)
        try:
            persist_state(config["state_path"], state)
        except StateError as exc:
            logger.error("%s", sanitize_secret(str(exc), config["bark_key"]))
            return EXIT_STATE_ERROR

        logger.info("no new release: latest_tag=%s", release_info["tag_name"])
        return EXIT_SUCCESS

    return process_pending_notification(
        args=args,
        config=config,
        state=state,
        started_at=started_at,
        started_at_iso=started_at_iso,
        etag=etag,
        last_modified=last_modified,
        logger=logger,
        notify_reason=notify_reason,
    )


def main(argv: List[str]) -> int:
    args = parse_args(argv)

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_CONFIG_ERROR

    logger = setup_logger(config, args.verbose)

    start_monotonic = time.monotonic()
    code = run(args, config, logger)
    elapsed_ms = int((time.monotonic() - start_monotonic) * 1000)
    logger.info("run finished exit_code=%s elapsed_ms=%s", code, elapsed_ms)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
