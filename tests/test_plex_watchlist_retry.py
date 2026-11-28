"""Tests for resilient Plex watchlist fetch retries on transient network/DNS errors."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
import requests

from plex_api import ServerUser, WatchlistItem
from plex_watchlist import PlexWatchlistService


def _service() -> PlexWatchlistService:
    return PlexWatchlistService(plex_token="token", plex_url="http://plex:32400")


def test_remove_via_plexapi_retries_name_resolution_then_succeeds() -> None:
    service = _service()
    account = MagicMock()
    plex_item = MagicMock()
    plex_item.title = "Code 3"
    plex_item.guids = [MagicMock(id="tmdb://1161617")]

    dns_error = requests.exceptions.ConnectionError(
        "HTTPSConnectionPool(host='metadata.provider.plex.tv', port=443): "
        "Max retries exceeded (NameResolutionError: Failed to resolve "
        "'metadata.provider.plex.tv' ([Errno -3] Temporary failure in name resolution))"
    )

    with (
        patch.object(
            service._client,
            "fetch_plexapi_watchlist",
            side_effect=[dns_error, dns_error, [plex_item]],
        ) as fetch,
        patch.object(service._client, "watchlist_item_from_plexapi") as to_item,
        patch.object(service._client, "remove_plexapi_watchlist_item", return_value=True),
        patch("plex_watchlist.time.sleep") as sleep,
    ):
        to_item.return_value = WatchlistItem(
            rating_key="1",
            title="Code 3",
            guids=("tmdb://1161617", "imdb://tt26394837"),
            item_type="movie",
        )
        removed = service._remove_via_plexapi(
            account,
            "noemi.92",
            libtype="movie",
            tvdb_id=None,
            tmdb_id=1161617,
            imdb_id="tt26394837",
            title="Code 3",
        )

    assert removed == 1
    assert fetch.call_count == 3
    assert sleep.call_args_list == [((2,),), ((4,),)]


def test_remove_via_plexapi_gives_up_after_retries() -> None:
    service = _service()
    account = MagicMock()
    dns_error = requests.exceptions.ConnectionError("NameResolutionError")

    with (
        patch.object(
            service._client,
            "fetch_plexapi_watchlist",
            side_effect=dns_error,
        ) as fetch,
        patch("plex_watchlist.time.sleep") as sleep,
    ):
        removed = service._remove_via_plexapi(
            account,
            "noemi.92",
            libtype="movie",
            tvdb_id=None,
            tmdb_id=1161617,
            imdb_id=None,
            title="Code 3",
        )

    assert removed == 0
    assert fetch.call_count == 3
    assert sleep.call_count == 2


def test_graphql_watchlist_fetch_retries_connection_error() -> None:
    service = _service()
    user = ServerUser(
        user_id=1,
        name="friend",
        uuid="abc",
        token=None,
        source="shared",
    )
    item = WatchlistItem(
        rating_key="1",
        title="Code 3",
        guids=("tmdb://1161617",),
        item_type="movie",
    )

    with (
        patch.object(service._client, "get_myplex_account", return_value=None),
        patch.object(
            service._client,
            "fetch_watchlist_items",
            side_effect=[requests.Timeout("timed out"), [item]],
        ) as fetch,
        patch("plex_watchlist.time.sleep") as sleep,
    ):
        # Without write access we still retry the read so callers see a consistent attempt
        removed = service._remove_from_user_watchlist(
            user,
            libtype="movie",
            tvdb_id=None,
            tmdb_id=1161617,
            imdb_id=None,
            title="Code 3",
        )

    assert removed == 0  # cannot remove without token, but fetch was retried
    assert fetch.call_count == 2
    sleep.assert_called_once_with(2)
