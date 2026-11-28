"""Tests for webhook cleanup deduplication and in-flight locking."""

from __future__ import annotations

import threading
import time
from unittest.mock import MagicMock

import background_tasks as bt


def setup_function() -> None:
    bt.reset_dedupe_state_for_tests()


def test_duplicate_cleanup_skipped_while_inflight() -> None:
    started = threading.Event()
    release = threading.Event()
    calls = []

    def slow_cleanup(**kwargs):
        calls.append(kwargs)
        started.set()
        release.wait(timeout=5)
        return 1

    assert bt.submit_watchlist_cleanup(
        "radarr movie cleanup",
        slow_cleanup,
        dedupe_key="radarr:tmdb:1161617",
        title="Code 3",
        tmdb_id=1161617,
    )
    assert started.wait(timeout=2)

    skipped = bt.submit_watchlist_cleanup(
        "radarr movie cleanup",
        slow_cleanup,
        dedupe_key="radarr:tmdb:1161617",
        title="Code 3",
        tmdb_id=1161617,
    )
    assert skipped is False
    assert len(calls) == 1

    release.set()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and bt.inflight_count_for_tests() > 0:
        time.sleep(0.05)
    assert bt.inflight_count_for_tests() == 0


def test_duplicate_cleanup_skipped_within_ttl_after_finish() -> None:
    cleanup = MagicMock(return_value=1)

    assert bt.submit_watchlist_cleanup(
        "radarr movie cleanup",
        cleanup,
        dedupe_key="radarr:tmdb:1",
        title="A",
        tmdb_id=1,
    )
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and cleanup.call_count < 1:
        time.sleep(0.01)
    assert cleanup.call_count == 1

    assert (
        bt.submit_watchlist_cleanup(
            "radarr movie cleanup",
            cleanup,
            dedupe_key="radarr:tmdb:1",
            title="A",
            tmdb_id=1,
        )
        is False
    )
    time.sleep(0.1)
    assert cleanup.call_count == 1


def test_different_media_keys_run_in_parallel() -> None:
    barriers = [threading.Event(), threading.Event()]
    order = []

    def make_cleanup(idx: int):
        def cleanup(**kwargs):
            order.append(idx)
            barriers[idx].set()
            # Wait briefly so both can be in-flight together
            time.sleep(0.05)
            return 0

        return cleanup

    assert bt.submit_watchlist_cleanup(
        "radarr movie cleanup",
        make_cleanup(0),
        dedupe_key="radarr:tmdb:10",
        title="One",
        tmdb_id=10,
    )
    assert bt.submit_watchlist_cleanup(
        "radarr movie cleanup",
        make_cleanup(1),
        dedupe_key="radarr:tmdb:20",
        title="Two",
        tmdb_id=20,
    )
    assert barriers[0].wait(timeout=2)
    assert barriers[1].wait(timeout=2)
    assert set(order) == {0, 1}


def test_build_dedupe_key_prefers_stable_ids() -> None:
    assert bt.build_dedupe_key("radarr", tmdb_id=1161617, imdb_id="tt26394837", title="Code 3") == (
        "radarr:tmdb:1161617"
    )
    assert bt.build_dedupe_key("sonarr", tvdb_id=360893, tmdb_id=87108, title="Chernobyl") == (
        "sonarr:tvdb:360893"
    )
    assert bt.build_dedupe_key("radarr", imdb_id="tt1306980", title="50/50") == "radarr:imdb:tt1306980"
