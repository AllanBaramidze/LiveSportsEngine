"""Pure functions that turn raw Polymarket JSON into the app's own types.

No network and no database here, so every function can be tested against a saved JSON file.
"""

from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError

from src.schemas.polymarket_matches import PolymarketGame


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


# TODO(poly 1): finish parse_market (once per game). Gamma `/markets?slug=` -> PolymarketMatchCreate.
#   1. empty list -> None
#   2. pick the market with sportsMarketType == "moneyline"
#   3. enableOrderBook false or closed true -> None
#   4. json.loads `outcomes` and `clobTokenIds` (both are JSON strings), zip(strict=True)
#   5. map home/away by team name, never list order; no unique match -> ValueError.
#      same_team lives in services/game_matching.py: move it to a shared module first,
#      the parser shouldn't import from services.
#   6. fill: conditionId, events[0].gameId, events[0].startTime, orderPriceMinTickSize,
#      orderMinSize, feeSchedule.rate (0 if feesEnabled is false), secondsDelay, clearBookOnStart
def parse_market(markets: list[dict[str, Any]], espn_id: str, home_team: str, away_team: str):
    raise NotImplementedError


# TODO(poly 6): parse_gamma_snapshot (every poll): the Gamma half of an observation.
#   - home is first only if clobTokenIds[0] == the stored home_token_id (no name matching here)
#   - otherwise flip: bid = 1 - ask, ask = 1 - bid, last = 1 - last, price = outcomePrices[1]
#   - also: spread, volume, liquidity, updatedAt. Missing values -> None
#   - same function for pre and live games

# TODO(poly 7): parse_book (every poll): the CLOB book of the home token.
#   - the API lists levels worst first: reverse, keep the best 10
#   - levels as (float, float) pairs, because JSONB can't store Decimal
#   - bid_depth / ask_depth = total size of the kept levels
#   - `timestamp` is epoch milliseconds -> aware UTC datetime. Empty book is normal at tip-off
