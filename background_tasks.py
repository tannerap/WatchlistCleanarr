"""Run watchlist cleanup outside the webhook request thread."""

from __future__ import annotations

import atexit
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

logger = logging.getLogger(__name__)

# Collapse duplicate Radarr/Sonarr webhooks for the same media while a cleanup
# is running, and for a short window after it finishes.
DEDUP_TTL_SEC = 30.0

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="watchlist-cleanup")
atexit.register(lambda: _executor.shutdown(wait=True, cancel_futures=False))

_dedupe_lock = threading.Lock()
_inflight_keys: set[str] = set()
_recent_keys: dict[str, float] = {}


def reset_dedupe_state_for_tests() -> None:
    """Clear dedupe state between unit tests."""
    with _dedupe_lock:
        _inflight_keys.clear()
        _recent_keys.clear()


def inflight_count_for_tests() -> int:
    with _dedupe_lock:
        return len(_inflight_keys)


def build_dedupe_key(
    source: str,
    *,
    tmdb_id: int | None = None,
    tvdb_id: int | None = None,
    imdb_id: str | None = None,
    title: str | None = None,
) -> str | None:
    """Stable lock key for a media item (e.g. radarr:tmdb:1161617)."""
    source = source.lower().strip()
    if source == "radarr":
        if tmdb_id is not None:
            return f"radarr:tmdb:{tmdb_id}"
        if imdb_id:
            normalized = imdb_id if imdb_id.startswith("tt") else f"tt{imdb_id}"
            return f"radarr:imdb:{normalized}"
        if title:
            return f"radarr:title:{title.strip().lower()}"
        return None

    if source == "sonarr":
        if tvdb_id is not None:
            return f"sonarr:tvdb:{tvdb_id}"
        if tmdb_id is not None:
            return f"sonarr:tmdb:{tmdb_id}"
        if imdb_id:
            normalized = imdb_id if imdb_id.startswith("tt") else f"tt{imdb_id}"
            return f"sonarr:imdb:{normalized}"
        if title:
            return f"sonarr:title:{title.strip().lower()}"
        return None

    return None


def _prune_recent_locked(now: float) -> None:
    expired = [key for key, expires_at in _recent_keys.items() if expires_at <= now]
    for key in expired:
        del _recent_keys[key]


def _try_acquire_dedupe(key: str | None) -> bool:
    """Return True if this task should run; False if it is a duplicate."""
    if not key:
        return True

    now = time.monotonic()
    with _dedupe_lock:
        _prune_recent_locked(now)
        if key in _inflight_keys:
            return False
        expires_at = _recent_keys.get(key)
        if expires_at is not None and expires_at > now:
            return False
        _inflight_keys.add(key)
        return True


def _release_dedupe(key: str | None) -> None:
    if not key:
        return
    with _dedupe_lock:
        _inflight_keys.discard(key)
        _recent_keys[key] = time.monotonic() + DEDUP_TTL_SEC


def submit_watchlist_cleanup(
    task_name: str,
    cleanup: Callable[..., int],
    *,
    dedupe_key: str | None = None,
    **kwargs: Any,
) -> bool:
    """Queue Plex watchlist cleanup and return immediately to the webhook caller.

    Returns False when the job was skipped because an identical cleanup is
    already in flight or was completed within the dedupe TTL window.
    """

    title = kwargs.get("title", "unknown")
    if not _try_acquire_dedupe(dedupe_key):
        logger.info(
            "Skipping duplicate background %s for '%s' (key=%s)",
            task_name,
            title,
            dedupe_key,
        )
        return False

    def _run() -> None:
        try:
            removed_count = cleanup(**kwargs)
            logger.info(
                "Background %s finished for '%s': removedFromWatchlists=%d",
                task_name,
                title,
                removed_count,
            )
        except Exception as exc:
            logger.error(
                "Background %s failed for '%s': %s",
                task_name,
                title,
                exc,
                exc_info=True,
            )
        finally:
            _release_dedupe(dedupe_key)

    _executor.submit(_run)
    logger.info("Queued background %s for '%s'", task_name, title)
    return True
