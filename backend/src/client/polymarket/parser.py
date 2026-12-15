"""Pure functions that turn raw Polymarket JSON into the app's own types.

No network and no database here, so every function can be tested against a saved JSON file.
"""
import json
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import AwareDatetime, TypeAdapter, ValidationError

from src.client.polymarket.team_names import same_team
from src.schemas.polymarket_matches import PolymarketGame, PolymarketMatchCreate

_AWARE_DATETIME = TypeAdapter(AwareDatetime)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_TOP_LEVELS = 10


def parse_games(events: Iterable[dict[str, Any]]) -> list[PolymarketGame]:
    """Keep the events that are games and reduce each to a `PolymarketGame`.

    A game is a top-level event (no `parentEventId`) with a slug, an aware start time, and
    exactly one home and one away team. Props and "first TD scorer" events share the game's
    teams and start time but have a parent, so they are dropped. `gameId` is not required:
    real 2025 NFL games had none.

    Args:
        events: Raw Gamma events.

    Returns:
        One entry per slug. Unusable events are skipped, so one bad event can't hide the others.
    """
    games: dict[str, PolymarketGame] = {}  # by slug: an event can appear on two pages
    for event in events:
        slug, teams = event.get("slug"), event.get("teams")
        if event.get("parentEventId") or not slug or not teams or len(teams) != 2:
            continue
        names = {team.get("ordering"): team.get("name") for team in teams}
        if not names.get("home") or not names.get("away"):
            continue
        try:
            games[slug] = PolymarketGame(
                slug=slug, home_team=names["home"], away_team=names["away"], start=event.get("startTime")
            )
        except ValidationError:  # missing, unreadable or timezone-less start time
            continue
    return list(games.values())


def parse_market(
    markets: list[dict[str, Any]], espn_id: str, home_team: str, away_team: str
) -> PolymarketMatchCreate | None:
    """Reduce a game's Gamma markets to one `PolymarketMatchCreate`.

    Only the moneyline market is used. A closed market or one without an order book is
    skipped. Home and away are found by team name, never by list order, so the saved token
    ids stay on the right side whatever order Polymarket lists the outcomes in.

    Args:
        markets: Raw Gamma markets from `/markets?slug=`.
        espn_id: The game (`matches.espn_id`).
        home_team: ESPN's home team name.
        away_team: ESPN's away team name.

    Returns:
        The market to insert, or `None` when there is no open moneyline market to track.

    Raises:
        ValueError: The moneyline market has unreadable outcomes or tokens, does not match
            exactly one home and one away team, or is missing a required field.
    """
    # Get Market, -> MarketType == "moneyLine"
    market = next((m for m in markets if m.get("sportsMarketType") == "moneyline"), None)
    if market is None:
        return None

    if market.get("closed") or not market.get("enableOrderBook"):
        return None

    slug = market.get("slug")

    try:
        outcomes = json.loads(market["outcomes"])
        tokens = json.loads(market["clobTokenIds"])
    except (KeyError, TypeError, json.JSONDecodeError) as err:
        raise ValueError(f"{slug}: unreadable outcomes or clobTokenIds") from err

    if len(outcomes) != 2 or len(tokens) !=2:
        raise ValueError(f"{slug}: expected 2 outcomes and 2 tokens, got {outcomes} and {len(tokens)}")


    # Which index is home, which is away. Collect every hit, not the first.
    home_hits = [i for i, name in enumerate(outcomes) if same_team(home_team, name)]
    away_hits = [i for i, name in enumerate(outcomes) if same_team(away_team, name)]
    if len(home_hits) != 1 or len(away_hits) != 1 or home_hits == away_hits:
        raise ValueError(
            f"{slug}: can't match outcomes {outcomes} to home {home_team!r} and away {away_team!r}"
        )
    home_i, away_i = home_hits[0], away_hits[0]

    event = (market.get("events") or [{}])[0]

    try:
        fee_rate = market["feeSchedule"]["rate"] if market.get("feesEnabled") else 0
        return PolymarketMatchCreate(
            espn_id=espn_id,
            market_type="moneyline",
            condition_id=market["conditionId"],
            home_token_id=tokens[home_i],
            away_token_id=tokens[away_i],
            poly_game_id=event.get("gameId"),
            poly_start=event.get("startTime"),
            tick_size=Decimal(str(market["orderPriceMinTickSize"])),
            min_order_size=Decimal(str(market["orderMinSize"])),
            fee_rate=Decimal(str(fee_rate)),
            seconds_delay=market["secondsDelay"],
            clear_book_on_start=market["clearBookOnStart"],
        )
    except (KeyError, TypeError, InvalidOperation, ValidationError) as err:
        raise ValueError(f"{slug}: moneyline market is missing or has a bad field") from err


def _decimal_or_none(value: Any) -> Decimal | None:
    """A number as Decimal through its string form. A missing value stays `None`, never 0."""
    if value is None:
        return None
    return Decimal(str(value))


def _flip(value: Decimal | None) -> Decimal | None:
    """The other side's price: `1 - value`, with `None` staying `None` rather than `1`."""
    if value is None:
        return None
    return Decimal(1) - value


def parse_gamma_snapshot(market: Mapping[str, Any], home_token_id: str) -> dict[str, Any]:
    """Turn one Gamma market into the Gamma half of an observation, from the home side.

    Gamma's bid, ask and last-trade fields belong to the first outcome. When home is the
    second outcome, they are flipped: home bid = 1 - away ask, home ask = 1 - away bid,
    home last trade = 1 - away last trade. Home's displayed price comes from the home
    outcome's own index. Spread, volume and liquidity describe the whole market unchanged.

    Returns a plain dict, not a second model: its keys match
    `PolymarketObservationCreate`, so the service merges it with `parse_book`'s dict and
    the schema validates the combined row in one place.

    Args:
        market: One raw Gamma market (an item from `/markets?slug=`).
        home_token_id: The saved CLOB token of the home outcome.

    Returns:
        The Gamma fields of `PolymarketObservationCreate`, with missing values as `None`.

    Raises:
        ValueError: If `clobTokenIds` is unreadable or does not contain `home_token_id`, or
            if a price, volume, liquidity or `updatedAt` value cannot be parsed.
    """
    slug = market.get("slug")
    try:
        tokens = json.loads(market["clobTokenIds"])
    except (KeyError, TypeError, json.JSONDecodeError) as err:
        raise ValueError(f"{slug}: unreadable clobTokenIds") from err
    if not isinstance(tokens, list) or len(tokens) != 2:
        raise ValueError(f"{slug}: expected 2 clobTokenIds, got {tokens!r}")

    if tokens[0] == home_token_id:
        home_i, home_first = 0, True
    elif tokens[1] == home_token_id:
        home_i, home_first = 1, False
    else:
        raise ValueError(f"{slug}: home token {home_token_id!r} is not in {tokens!r}")

    raw_prices = market.get("outcomePrices")
    prices: list[Any] = []
    if raw_prices is not None:
        try:
            parsed_prices = json.loads(raw_prices)
        except (TypeError, json.JSONDecodeError) as err:
            raise ValueError(f"{slug}: unreadable outcomePrices") from err
        if not isinstance(parsed_prices, list):
            raise ValueError(f"{slug}: outcomePrices is not a list: {parsed_prices!r}")
        prices = parsed_prices

    try:
        home_price = _decimal_or_none(prices[home_i] if home_i < len(prices) else None)
        best_bid = _decimal_or_none(market.get("bestBid"))
        best_ask = _decimal_or_none(market.get("bestAsk"))
        last_trade_price = _decimal_or_none(market.get("lastTradePrice"))
        spread = _decimal_or_none(market.get("spread"))
        volume = _decimal_or_none(market.get("volume"))
        liquidity = _decimal_or_none(market.get("liquidity"))
    except (InvalidOperation, TypeError, ValueError) as err:
        raise ValueError(f"{slug}: unreadable Gamma price field") from err

    if not home_first:
        best_bid, best_ask = _flip(best_ask), _flip(best_bid)
        last_trade_price = _flip(last_trade_price)

    gamma_updated_at = None
    raw_updated_at = market.get("updatedAt")
    if raw_updated_at is not None:
        try:
            gamma_updated_at = _AWARE_DATETIME.validate_python(raw_updated_at).astimezone(UTC)
        except ValidationError as err:
            raise ValueError(f"{slug}: unreadable updatedAt {raw_updated_at!r}") from err

    return {
        "gamma_updated_at": gamma_updated_at,
        "home_price": home_price,
        "best_bid": best_bid,
        "best_ask": best_ask,
        "spread": spread,
        "last_trade_price": last_trade_price,
        "volume": volume,
        "liquidity": liquidity,
    }


def _book_levels(levels: Iterable[Mapping[str, Any]], *, reverse: bool) -> list[list[float]]:
    """Top book levels best first, each stored as `[price, size]` floats.

    Sorting uses Decimal prices so "0.1" and "0.10" compare numerically, not as text; the
    API's own order (worst first in live responses) is never trusted.
    """
    prepared = [(Decimal(str(level["price"])), level) for level in levels]
    prepared.sort(key=lambda pair: pair[0], reverse=reverse)
    return [[float(level["price"]), float(level["size"])] for _, level in prepared[:_TOP_LEVELS]]


def _stored_depth(levels: list[list[float]]) -> Decimal:
    """Total size of the stored levels; an empty book is a real `0`, not missing data."""
    return sum((Decimal(str(size)) for _, size in levels), Decimal(0))


def parse_book(book: Mapping[str, Any]) -> dict[str, Any]:
    """Turn one CLOB order book into the book half of an observation.

    Levels are re-sorted by numeric price: bids highest first, asks lowest first, keeping
    at most 10 of each. Depths sum only those stored levels. An empty book is normal (around
    tip-off for `clearBookOnStart` markets): it becomes empty lists and depth `0`, unlike a
    failed request, which the service stores as all `None`.

    Returns a plain dict, not a second model: its keys match
    `PolymarketObservationCreate`, so the service merges it with `parse_gamma_snapshot`'s
    dict and the schema validates the combined row in one place.

    Args:
        book: One raw CLOB book (an item from `/books` for the home token).

    Returns:
        The book fields of `PolymarketObservationCreate`. Levels are `[price, size]` floats
        because JSONB cannot encode Decimal.

    Raises:
        ValueError: If a level or the `timestamp` cannot be parsed.
    """
    try:
        bids = _book_levels(book.get("bids") or [], reverse=True)
        asks = _book_levels(book.get("asks") or [], reverse=False)
    except (KeyError, InvalidOperation, TypeError, ValueError) as err:
        raise ValueError("unreadable CLOB book levels") from err

    raw_timestamp = book.get("timestamp")
    book_time = None
    if raw_timestamp is not None:
        try:
            # Epoch milliseconds added to the epoch avoids float precision loss.
            book_time = _EPOCH + timedelta(milliseconds=int(raw_timestamp))
        except (TypeError, ValueError, OverflowError) as err:
            raise ValueError(f"unreadable CLOB timestamp {raw_timestamp!r}") from err

    return {
        "book_time": book_time,
        "bids": bids,
        "asks": asks,
        "bid_depth": _stored_depth(bids),
        "ask_depth": _stored_depth(asks),
    }
