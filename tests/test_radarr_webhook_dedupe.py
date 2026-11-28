"""Webhook-level coverage for duplicate Radarr MovieFileDelete events."""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import background_tasks as bt


def setup_function() -> None:
    bt.reset_dedupe_state_for_tests()


def test_second_identical_radarr_webhook_is_deduplicated(tmp_path) -> None:
    os.environ["CONFIG_DIR"] = str(tmp_path)
    os.environ.setdefault("PLEX_TOKEN", "test-token")

    # Import after CONFIG_DIR is writable so init_config() succeeds.
    from app import app

    payload = {
        "eventType": "MovieFileDelete",
        "deleteReason": "manual",
        "movie": {
            "title": "Code 3",
            "tmdbId": 1161617,
            "imdbId": "tt26394837",
        },
    }
    cleanup = MagicMock(return_value=1)
    service = MagicMock()
    service.remove_movie_from_all_watchlists = cleanup

    with (
        patch("app.is_authorized", return_value=True),
        patch("app.get_plex_service", return_value=service),
        patch("background_tasks._executor") as executor,
    ):
        # Run submitted jobs synchronously so dedupe state updates before the 2nd request
        def run_now(fn):
            fn()
            return MagicMock()

        executor.submit.side_effect = run_now

        client = app.test_client()
        first = client.post("/webhook/radarr", json=payload)
        second = client.post("/webhook/radarr", json=payload)

    assert first.status_code == 200
    assert first.get_json()["status"] == "accepted"
    assert second.status_code == 200
    assert second.get_json()["status"] == "deduplicated"
    assert cleanup.call_count == 1
