"""ORM models: one class per Postgres table.

Schema changes are made here and then turned into an Alembic migration
(`alembic revision --autogenerate`); always read the generated file before applying it.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Common base class; its metadata is what Alembic compares the database against."""


class Match(Base):
    """One row per game, created by the daily schedule ingest and kept current by the pollers.

    Attributes:
        id: Internal surrogate key.
        espn_id: ESPN event id; unique, and the key that upserts and foreign keys use.
        sport: ESPN sport name (`basketball`, `football`, `baseball`).
        league: League code (`nba`, `nfl`, `mlb`).
        matchup: Display name, e.g. "Washington Wizards at Charlotte Hornets".
        status: `pre` (not started), `in` (live) or `post` (finished).
        home_team: Home team display name.
        home_score: Latest home score, stored as text because ESPN sends text.
        away_team: Away team display name.
        away_score: Latest away score, stored as text.
        date: Scheduled start time (UTC instant).
        poly_slug: Polymarket event slug used to find this game's market; `None` if unknown.
            Copied from Polymarket by `services/polymarket_link.py`, never built from parts.
        predicted_home: ESPN's pregame home win chance, 0 to 100.
        predicted_away: ESPN's pregame away win chance, 0 to 100.
        predicted_tie: Pregame tie chance, 0 to 100; `None` when ESPN sends none.
        pts_margin_diff: Predicted point margin from home's side; positive means home is favored.
        home_expected_pts: Expected home points; `None` when ESPN sends none.
        away_expected_pts: Expected away points; `None` when ESPN sends none.
        matchup_quality: ESPN's matchup quality score.
        predicted_at: When ESPN last changed the prediction.

    The prediction columns are overwritten while the game is `pre` and stay `None` for a game
    that never had one saved.
    """

    __tablename__ = "matches"

    id: Mapped[int] = mapped_column(primary_key=True)
    espn_id: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    sport: Mapped[str]
    league: Mapped[str] = mapped_column(String(16))
    matchup: Mapped[str] 
    # ESPN's status.type.state: "pre" | "in" | "post". The default fills existing rows.
    status: Mapped[str] = mapped_column(String(8), server_default="pre")
    home_team: Mapped[str] 
    home_score: Mapped[str] = mapped_column(String(16), server_default="0")
    away_team: Mapped[str] 
    away_score: Mapped[str] = mapped_column(String(16), server_default="0")
    date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    poly_slug: Mapped[str | None]
    predicted_home: Mapped[Decimal | None]
    predicted_away: Mapped[Decimal | None]
    predicted_tie: Mapped[Decimal | None]
    pts_margin_diff: Mapped[Decimal | None]
    home_expected_pts: Mapped[Decimal | None]
    away_expected_pts: Mapped[Decimal | None]
    matchup_quality: Mapped[Decimal | None]
    predicted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


    def __repr__(self) -> str:
        return f"Match(espn_id={self.espn_id!r}, matchup={self.matchup!r})"

class EspnObservation(Base):
    """One ESPN win-probability reading for one play of a live game.

    Rows are appended by the in-game poller and never updated. A *changed* probability on a
    play ESPN already reported becomes a new row, so the table is the live record of what
    ESPN said and when, including its later corrections.

    Three different times are stored; do not mix them up:
        * `wall_clock`: when the play happened in the real world (from ESPN).
        * `period` + `clock`: where in the game it happened.
        * `ingest_time`: when this app received the reading.

    Attributes:
        id: Surrogate key (not consecutive: ignored inserts still consume sequence values).
        espn_id: The game, a foreign key to `matches.espn_id`.
        play_id: ESPN play id; ESPN keeps one probability per play under the same id.
        wall_clock: Real-world time of the play.
        ingest_time: When this app received the reading (UTC).
        period: Quarter, period or inning number.
        clock: In-game clock text; `None` for sports without one (MLB).
        espn_home_prob: Home win probability, 0 to 1.
        espn_tie_prob: Tie probability, 0 to 1; `None` when ESPN sends none.
        espn_away_prob: Away win probability, 0 to 1.
        espn_reading_count: ESPN's reading count at that poll. A jump of more than 1 between
            stored rows means readings arrived between polls; a drop means ESPN deleted some.
        home_score: Home score after the play.
        away_score: Away score after the play.
    """

    __tablename__ = "espn_observations"

    __table_args__ = (
        # "Same reading" = same game, play and probabilities. NULLS NOT DISTINCT makes two rows
        # with a NULL tie probability count as equal, so repeat polls are rejected as intended.
        UniqueConstraint(
            "espn_id", "play_id", "espn_home_prob", "espn_tie_prob" ,"espn_away_prob",
            name="uq_espn_observations_reading",
            postgresql_nulls_not_distinct=True,
        ),
        # Serves "this game's readings in time order".
        Index("ix_espn_observations_espn_id_wall_clock", "espn_id", "wall_clock"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    espn_id: Mapped[str] = mapped_column(ForeignKey("matches.espn_id"))
    play_id: Mapped[str]
    wall_clock: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ingest_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period: Mapped[int]
    clock: Mapped[str | None]
    espn_home_prob: Mapped[Decimal] = mapped_column(Numeric)
    espn_tie_prob: Mapped[Decimal | None] = mapped_column(Numeric)
    espn_away_prob: Mapped[Decimal] = mapped_column(Numeric)
    espn_reading_count: Mapped[int] = mapped_column(Integer)
    home_score: Mapped[int] = mapped_column(Integer)
    away_score: Mapped[int] = mapped_column(Integer)

class PolymarketMatch(Base):
    """One Polymarket market for one game: the fixed details needed to price and record it.

    Created once, when the game's market is first looked up, and never updated. Prices are not
    stored here; they go to `polymarket_observations`.

    Attributes:
        id: Surrogate key; what `polymarket_observations.market_id` points to.
        espn_id: The game, a foreign key to `matches.espn_id`.
        market_type: `moneyline` for now; spreads and totals would be further rows.
        condition_id: Polymarket's id for the market (`conditionId`).
        home_token_id: CLOB token of the home team's outcome. Text: about 77 digits long.
        away_token_id: CLOB token of the away team's outcome.
        poly_game_id: Polymarket's id for the game (`events[0].gameId`); `None` if missing.
        poly_start: Polymarket's start time (`events[0].startTime`). ESPN's `matches.date` stays
            the source of truth; this is kept to compare.
        tick_size: Smallest price step (`orderPriceMinTickSize`), e.g. 0.01.
        min_order_size: Smallest order, in shares (`orderMinSize`).
        fee_rate: Taker fee rate (`feeSchedule.rate`); 0 when `feesEnabled` is false.
            Fee per share = fee_rate * p * (1 - p).
        seconds_delay: Delay Polymarket applies to in-play orders (`secondsDelay`).
        clear_book_on_start: Whether resting orders are cancelled at the start
            (`clearBookOnStart`): expect an empty book around tip-off.
        created_at: When this row was inserted.
    """

    __tablename__ = "polymarket_matches"

    __table_args__ = (
        # One market of each type per game.
        UniqueConstraint("espn_id", "market_type", name="uq_polymarket_matches_espn_id_market_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    espn_id: Mapped[str] = mapped_column(ForeignKey("matches.espn_id"))
    market_type: Mapped[str] = mapped_column(String(16))
    condition_id: Mapped[str] = mapped_column(unique=True)
    home_token_id: Mapped[str]
    away_token_id: Mapped[str]
    poly_game_id: Mapped[int | None]
    poly_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tick_size: Mapped[Decimal] = mapped_column(Numeric)
    min_order_size: Mapped[Decimal] = mapped_column(Numeric)
    fee_rate: Mapped[Decimal] = mapped_column(Numeric)
    seconds_delay: Mapped[int]
    clear_book_on_start: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        return f"PolymarketMatch(espn_id={self.espn_id!r}, market_type={self.market_type!r})"


class PolymarketObservation(Base):
    """One poll of one Polymarket market: Gamma's summary plus the CLOB order book.

    Rows are appended by the snapshot poller and never updated.

    Every price is from the **home team's view**, whatever order Polymarket lists the outcomes
    in. Gamma's `bestBid`, `bestAsk` and `lastTradePrice` belong to the first outcome, so when
    that is the away team they are flipped (home bid = 1 - away ask, home ask = 1 - away bid,
    home last trade = 1 - away last trade). The book is the home token's own book.

    Gamma and the CLOB are separate requests, so either half of a row can be `None` while the
    other is filled. The book can also be empty around tip-off (`clear_book_on_start`).

    Three different times are stored; do not mix them up:
        * `ingest_time`: when this app received the data (UTC).
        * `gamma_updated_at`: when Gamma last changed the market (`updatedAt`).
        * `book_time`: the CLOB book's own `timestamp`.

    Attributes:
        id: Surrogate key.
        market_id: The market, a foreign key to `polymarket_matches.id`.
        status: The game's status when polled (`pre` or `in`).
        ingest_time: When this app received the data (UTC).
        gamma_updated_at: Gamma's `updatedAt`.
        home_price: Gamma's displayed price for the home outcome (`outcomePrices`).
        best_bid: Highest bid for home, from Gamma.
        best_ask: Lowest ask for home, from Gamma.
        spread: `best_ask - best_bid`, from Gamma.
        last_trade_price: Last traded price for home, from Gamma.
        volume: Total traded since the market opened (cumulative, not per poll). Subtract
            consecutive rows for the volume between polls.
        liquidity: Gamma's liquidity figure (Polymarket's own definition).
        book_time: The CLOB book's `timestamp`.
        bids: Home token's top bids, best first, as `[[price, size], ...]`.
        asks: Home token's top asks, best first, as `[[price, size], ...]`.
        bid_depth: Total size of the stored bid levels.
        ask_depth: Total size of the stored ask levels.
    """

    __tablename__ = "polymarket_observations"

    __table_args__ = (
        # Serves "this market's polls in time order".
        Index("ix_polymarket_observations_market_id_ingest_time", "market_id", "ingest_time"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    market_id: Mapped[int] = mapped_column(ForeignKey("polymarket_matches.id"))
    status: Mapped[str] = mapped_column(String(8))
    ingest_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Gamma
    gamma_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    home_price: Mapped[Decimal | None] = mapped_column(Numeric)
    best_bid: Mapped[Decimal | None] = mapped_column(Numeric)
    best_ask: Mapped[Decimal | None] = mapped_column(Numeric)
    spread: Mapped[Decimal | None] = mapped_column(Numeric)
    last_trade_price: Mapped[Decimal | None] = mapped_column(Numeric)
    volume: Mapped[Decimal | None] = mapped_column(Numeric)
    liquidity: Mapped[Decimal | None] = mapped_column(Numeric)
    # CLOB order book (home token)
    book_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bids: Mapped[list | None] = mapped_column(JSONB)
    asks: Mapped[list | None] = mapped_column(JSONB)
    bid_depth: Mapped[Decimal | None] = mapped_column(Numeric)
    ask_depth: Mapped[Decimal | None] = mapped_column(Numeric)
