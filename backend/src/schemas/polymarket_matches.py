from decimal import Decimal

from pydantic import AwareDatetime, BaseModel


class PolymarketGame(BaseModel):
    """One Polymarket game event, reduced to what is needed to recognize the game.

    Attributes:
        slug: The event's slug. An opaque id: never build one or read a date out of it.
        home_team: Polymarket's home team name (a nickname for NBA, the full name for NFL and MLB).
        away_team: Polymarket's away team name.
        start: Polymarket's scheduled start. Usually equal to ESPN's, occasionally hours off.
    """

    slug: str
    home_team: str
    away_team: str
    start: AwareDatetime


class PolymarketMatchCreate(BaseModel):
    """One game's Polymarket market, ready to be inserted into `polymarket_matches`.

    Field names match the columns on `PolymarketMatch`, so the repository can pass
    `model_dump()` straight into the insert. The database fills `id` and `created_at`.

    Attributes:
        espn_id: The game (`matches.espn_id`).
        market_type: `moneyline` for now.
        condition_id: Polymarket's market id (`conditionId`).
        home_token_id: CLOB token of the home outcome, matched by team name, never list order.
        away_token_id: CLOB token of the away outcome.
        poly_game_id: Polymarket's game id (`events[0].gameId`); `None` if missing.
        poly_start: Polymarket's start time (`events[0].startTime`); `None` if missing.
        tick_size: Smallest price step (`orderPriceMinTickSize`).
        min_order_size: Smallest order in shares (`orderMinSize`).
        fee_rate: Taker fee rate (`feeSchedule.rate`); 0 when `feesEnabled` is false.
        seconds_delay: In-play order delay in seconds (`secondsDelay`).
        clear_book_on_start: Whether the book is cleared at the start (`clearBookOnStart`).
    """

    espn_id: str
    market_type: str
    condition_id: str
    home_token_id: str
    away_token_id: str
    poly_game_id: int | None
    poly_start: AwareDatetime | None
    tick_size: Decimal
    min_order_size: Decimal
    fee_rate: Decimal
    seconds_delay: int
    clear_book_on_start: bool
