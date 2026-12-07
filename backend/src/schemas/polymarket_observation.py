from decimal import Decimal

from pydantic import AwareDatetime, BaseModel

# One order-book level: (price, size). Floats, not Decimal, because the levels are stored as
# JSONB and the JSON encoder can't write a Decimal.
Level = tuple[float, float]


class PolymarketObservationCreate(BaseModel):
    """One poll of one market, ready to be inserted into `polymarket_observations`.

    Field names match the columns on `PolymarketObservation`; the database fills `id`.
    Every price is from the home team's view (see `PolymarketObservation`). Gamma's and the
    CLOB's fields are each `None` when that request failed.

    Attributes:
        market_id: The market (`polymarket_matches.id`).
        status: The game's status when polled (`pre` or `in`).
        ingest_time: When this app received the data (UTC).
        gamma_updated_at: Gamma's `updatedAt`.
        home_price: Gamma's displayed price for the home outcome.
        best_bid: Highest bid for home, from Gamma (flipped if home is the second outcome).
        best_ask: Lowest ask for home, from Gamma (flipped if home is the second outcome).
        spread: Gamma's spread.
        last_trade_price: Last traded price for home, from Gamma.
        volume: Total traded since the market opened (cumulative).
        liquidity: Gamma's liquidity figure.
        book_time: The CLOB book's `timestamp`.
        bids: Home token's top bids, best (highest) first.
        asks: Home token's top asks, best (lowest) first.
        bid_depth: Total size of `bids`.
        ask_depth: Total size of `asks`.
    """

    market_id: int
    status: str
    ingest_time: AwareDatetime
    gamma_updated_at: AwareDatetime | None = None
    home_price: Decimal | None = None
    best_bid: Decimal | None = None
    best_ask: Decimal | None = None
    spread: Decimal | None = None
    last_trade_price: Decimal | None = None
    volume: Decimal | None = None
    liquidity: Decimal | None = None
    book_time: AwareDatetime | None = None
    bids: list[Level] | None = None
    asks: list[Level] | None = None
    bid_depth: Decimal | None = None
    ask_depth: Decimal | None = None
