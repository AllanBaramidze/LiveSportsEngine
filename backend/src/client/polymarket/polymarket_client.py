"""Async HTTP client for Polymarket's public APIs.

This module only fetches and returns raw JSON; interpreting it is the parser's job.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Self

from httpx import AsyncBaseTransport, AsyncClient

gammaURL = "https://gamma-api.polymarket.com"
'''Discover events and markets, and retrieve the metadata needed to work with them.'''

clobURL = "https://clob.polymarket.com"
'''Read live market state, then place and manage orders.'''

# Gamma returns at most 100 events per page and silently ignores a larger limit.
PAGE_SIZE = 100


def gamma_time(moment: datetime) -> str:
    """An aware datetime as the UTC text Gamma's filters expect."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class PolymarketClient:
    """Thin async wrapper around Polymarket. HTTP only: no parsing, no DB.

    Use as `async with PolymarketClient() as polymarket:` so the connection pool gets closed.
    """

    def __init__(self, timeout: float = 15.0, transport: AsyncBaseTransport | None = None) -> None:
        """Create the HTTP connection pool.

        Args:
            timeout: Seconds to wait for each request before raising.
            transport: Replaces the network in tests; leave as `None` otherwise.
        """
        self._http = AsyncClient(timeout=timeout, transport=transport)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self._http.aclose()

    async def list_game_events(self, tag_id: int, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Fetch every event of one league that starts in a time window, across all pages.

        `include_markets=false` matters: with markets, two days of NFL is 23 MB; without, 126 KB.

        Args:
            tag_id: The league's Polymarket tag.
            start: Earliest start (timezone-aware).
            end: Latest start (timezone-aware).

        Returns:
            The complete list of raw events, child events included. Never a partial list: callers
            treat a missing event as "not listed", so half a list would be worse than an error.

        Raises:
            httpx.HTTPStatusError: On a non-2xx response on any page.
            ValueError: On a body that isn't an event list, or a cursor that repeats.
        """
        params: dict[str, str | int] = {
            "tag_id": tag_id,
            "include_markets": "false",
            "limit": PAGE_SIZE,
            "start_time_min": gamma_time(start),
            "start_time_max": gamma_time(end),
        }
        events: list[dict[str, Any]] = []
        seen_cursors: set[str] = set()
        while True:
            response = await self._http.get(f"{gammaURL}/events/keyset", params=params)
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict) or not isinstance(body.get("events"), list):
                # ValueError, not TypeError: the data is bad, not the caller's argument.
                raise ValueError(f"Gamma returned no event list: {str(body)[:200]}")  # noqa: TRY004
            events.extend(body["events"])

            cursor = body.get("next_cursor")
            if not cursor:
                return events
            if cursor in seen_cursors:
                raise ValueError(f"Gamma repeated the page cursor {cursor!r}")
            seen_cursors.add(cursor)
            params["after_cursor"] = cursor

    async def get_market(self, slug: str) -> list[dict[str, Any]]:
        """Fetch the Gamma markets for one game's event slug.

        `closed=true` is deliberately not sent: once a game's market resolves, Gamma leaves
        it out and this returns `[]`. The live pipeline relies on that, and the parser turns
        an empty list into `None`, so a finished market is simply no longer tracked.

        Args:
            slug: The game's Polymarket event slug.

        Returns:
            The raw market list, normally the one moneyline market whose slug matches.

        Raises:
            httpx.HTTPStatusError: On a non-2xx response.
            ValueError: On a body that isn't a list.
        """
        response = await self._http.get(f"{gammaURL}/markets", params={"slug": slug})
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, list):
            # ValueError, not TypeError: the data is bad, not the caller's argument.
            raise ValueError(f"Gamma returned no market list: {str(body)[:200]}")  # noqa: TRY004
        return body

    async def get_books(self, token_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        """Fetch CLOB order books for many token ids in one POST request.

        The request body is a JSON list of `{"token_id": ...}` objects, and the response is
        matched by each book's `asset_id`, never by position. A token with no book is simply
        absent from the result. Polymarket's CLOB API docs (checked 2026-12-15) document no
        batch limit, so all ids are sent in one request; if a limit appears later, split the
        ids into chunks here and merge the maps.

        Args:
            token_ids: CLOB token ids, normally the home tokens of all polled markets.

        Returns:
            `{asset_id: raw book}` for the books that were returned. Empty input sends nothing.

        Raises:
            httpx.HTTPStatusError: On a non-2xx response.
            ValueError: On a body that isn't a list, or a book without an `asset_id`.
        """
        if not token_ids:
            return {}
        response = await self._http.post(
            f"{clobURL}/books",
            json=[{"token_id": token_id} for token_id in token_ids],
        )
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, list):
            # ValueError, not TypeError: the data is bad, not the caller's argument.
            raise ValueError(f"CLOB returned no book list: {str(body)[:200]}")  # noqa: TRY004
        books: dict[str, dict[str, Any]] = {}
        for book in body:
            if not isinstance(book, dict) or "asset_id" not in book:
                raise ValueError(f"CLOB returned a book without asset_id: {str(book)[:200]}")
            books[book["asset_id"]] = book
        return books
