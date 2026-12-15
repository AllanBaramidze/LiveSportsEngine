"""Create each game's Polymarket market row, then record price snapshots: fetch -> parse -> store."""

import asyncio
import logging
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from glide import GlideClient

from src.client.polymarket.parser import parse_book, parse_gamma_snapshot, parse_market
from src.client.polymarket.polymarket_client import PolymarketClient
from src.database import valkey as valkey_store
from src.database.database import SessionLocal
from src.database.models import Match, PolymarketMatch
from src.database.repositories import polymarket
from src.schemas.polymarket_matches import PolymarketMatchCreate
from src.schemas.polymarket_observation import PolymarketObservationCreate
from src.services.espn_ingest import MAX_OVERDUE

# Only games starting this soon need their market row; a game further out may not be listed yet.
MARKET_LEAD = timedelta(hours=24)
# Before the start, poll pregame markets from this close to tip-off.
SNAPSHOT_LEAD = timedelta(minutes=30)

log = logging.getLogger(__name__)


def _poly_slug(game: Match) -> str:
    """A game's Polymarket slug; the repository queries exclude unlinked games."""
    if game.poly_slug is None:
        raise ValueError(f"{game.espn_id}: game has no Polymarket slug")
    return game.poly_slug


async def create_markets() -> dict[str, int | None | BaseException]:
    """Fetch and store the moneyline market of every linked game starting within 24 hours.

    Games are read with a short session, then all requests are sent at once without a
    database connection open. Parsing errors stay with the game that caused them, and every
    new market is written in one commit.

    Returns:
        `{espn_id: new row id}`, `None` when there is nothing to track or the row already
        existed, or the exception for a game whose fetch or parse failed.
    """
    now = datetime.now(UTC)
    async with SessionLocal() as session:
        games = await polymarket.list_games_needing_market(
            session, now=now, lead=MARKET_LEAD, max_overdue=MAX_OVERDUE
        )
    if not games:
        return {}

    async with PolymarketClient() as client:
        responses = await asyncio.gather(
            *(client.get_market(_poly_slug(game)) for game in games),
            return_exceptions=True,
        )

    results: dict[str, int | None | BaseException] = {}
    parsed: list[PolymarketMatchCreate] = []
    for game, response in zip(games, responses, strict=True):
        if isinstance(response, BaseException):
            results[game.espn_id] = response
            continue
        try:
            market = parse_market(response, game.espn_id, game.home_team, game.away_team)
        except ValueError as error:
            results[game.espn_id] = error
            continue
        if market is None:
            results[game.espn_id] = None
            continue
        parsed.append(market)

    async with SessionLocal() as session:
        for market in parsed:
            results[market.espn_id] = await polymarket.insert_market(session, market)
        await session.commit()
    return results


def _gamma_half(
    market: PolymarketMatch, game: Match, response: list[dict[str, Any]] | BaseException
) -> tuple[dict[str, Any], BaseException | None]:
    """Parse the Gamma side for one game; on any failure return no fields and the reason."""
    if isinstance(response, BaseException):
        log.warning("[%s] Gamma snapshot failed: %r", game.espn_id, response)
        return {}, response
    matched = next((m for m in response if m.get("conditionId") == market.condition_id), None)
    if matched is None:
        reason = ValueError(f"Gamma returned no market {market.condition_id}")
        log.warning("[%s] Gamma snapshot skipped: %s", game.espn_id, reason)
        return {}, reason
    try:
        return parse_gamma_snapshot(matched, market.home_token_id), None
    except ValueError as error:
        log.warning("[%s] Gamma snapshot failed: %r", game.espn_id, error)
        return {}, error


def _book_half(
    market: PolymarketMatch, game: Match, books: dict[str, dict[str, Any]] | BaseException
) -> tuple[dict[str, Any], BaseException | None]:
    """Parse the CLOB side for one game; on any failure return no fields and the reason."""
    if isinstance(books, BaseException):
        return {}, books
    book = books.get(market.home_token_id)
    if book is None:
        reason = ValueError(f"CLOB returned no book for token {market.home_token_id}")
        log.debug("[%s] CLOB snapshot skipped: %s", game.espn_id, reason)
        return {}, reason
    try:
        return parse_book(book), None
    except ValueError as error:
        log.warning("[%s] CLOB snapshot failed: %r", game.espn_id, error)
        return {}, error


async def snapshot(
    valkey: GlideClient, statuses: Collection[str]
) -> dict[str, int | BaseException]:
    """Snapshot each selected market once: Gamma summary plus CLOB order book, home side.

    Both APIs are queried at the same time without a database connection open. Each half
    can fail on its own: a failed Gamma request leaves the Gamma columns `None`, and a failed
    or absent CLOB book leaves the book columns `None`. If both halves are missing nothing is
    inserted for that game. All observations are committed once, and only after that commit
    succeeds is each game's latest observation written to Valkey.

    Args:
        valkey: Connected Valkey client holding each game's latest Polymarket observation.
        statuses: Game statuses to poll, chosen by the caller (`pre` and/or `in`). Pregame
            games are filtered to starts within 30 minutes by the repository query.

    Returns:
        `{espn_id: new observation id}`, or the reason for a game that had no data at all.
    """
    now = datetime.now(UTC)
    async with SessionLocal() as session:
        rows = await polymarket.list_markets_to_poll(
            session, now=now, statuses=statuses, lead=SNAPSHOT_LEAD, max_overdue=MAX_OVERDUE
        )
    if not rows:
        return {}

    async with PolymarketClient() as client:
        gathered = await asyncio.gather(
            *(client.get_market(_poly_slug(game)) for _, game in rows),
            client.get_books([market.home_token_id for market, _ in rows]),
            return_exceptions=True,
        )
        gamma_responses = cast(list[list[dict[str, Any]] | BaseException], gathered[:-1])
        books_response = cast(dict[str, dict[str, Any]] | BaseException, gathered[-1])
        ingest_time = datetime.now(UTC)

    if isinstance(books_response, BaseException):
        log.warning("CLOB books request failed: %r", books_response)

    results: dict[str, int | BaseException] = {}
    latest: dict[str, PolymarketObservationCreate] = {}
    async with SessionLocal() as session:
        for (market, game), gamma_response in zip(rows, gamma_responses, strict=True):
            gamma_fields, gamma_error = _gamma_half(market, game, gamma_response)
            book_fields, book_error = _book_half(market, game, books_response)
            if not gamma_fields and not book_fields:
                results[game.espn_id] = gamma_error or book_error or ValueError("no snapshot data")
                continue
            observation = PolymarketObservationCreate(
                market_id=market.id,
                status=game.status,
                ingest_time=ingest_time,
                **gamma_fields,
                **book_fields,
            )
            results[game.espn_id] = await polymarket.insert_observation(session, observation)
            latest[game.espn_id] = observation
        await session.commit()

    # Only after the rows are committed: a Valkey price must never point at a row that rolled back.
    for espn_id, observation in latest.items():
        await valkey_store.set_latest_price(valkey, espn_id, observation)
    return results
