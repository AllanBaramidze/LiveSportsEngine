"""SQL for `polymarket_matches` and `polymarket_observations`. Never commits; the service does."""

from collections.abc import Collection, Sequence
from datetime import datetime, timedelta

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models import Match, PolymarketMatch, PolymarketObservation
from src.schemas.polymarket_matches import PolymarketMatchCreate
from src.schemas.polymarket_observation import PolymarketObservationCreate


async def insert_market(session: AsyncSession, market: PolymarketMatchCreate) -> int | None:
    """Insert one market, ignoring a repeat of the same game/type or condition id.

    The unique constraints are `(espn_id, market_type)` and `condition_id`. A market is
    created once and never updated afterwards.

    Args:
        session: Open session; the caller commits.
        market: The market to store.

    Returns:
        The new row's id, or `None` if the market already existed and nothing was inserted.
    """
    stmt = (
        insert(PolymarketMatch)
        .values(**market.model_dump())
        .on_conflict_do_nothing()
        .returning(PolymarketMatch.id)
    )
    return await session.scalar(stmt)


async def list_games_needing_market(
    session: AsyncSession, *, now: datetime, lead: timedelta, max_overdue: timedelta
) -> Sequence[Match]:
    """Linked games starting soon that have no moneyline market row yet, earliest first.

    A `pre` game is included only when its start is no more than `max_overdue` in the past, so
    a game ESPN never flipped to `in` is eventually dropped instead of retried forever. Live
    games (`in`) have no past cutoff.

    Args:
        session: Open session.
        now: The current time (timezone-aware).
        lead: How long before the start a game needs its market.
        max_overdue: How long after the scheduled start a `pre` game is still included.

    Returns:
        Games with a `poly_slug`, not finished, starting at or before `now + lead`, and with
        no moneyline row in `polymarket_matches`.
    """
    stmt = (
        select(Match)
        .where(Match.poly_slug.is_not(None))
        .where(Match.date <= now + lead)
        .where(
            or_(
                Match.status == "in",
                and_(Match.status == "pre", Match.date >= now - max_overdue),
            )
        )
        .where(
            ~exists(
                select(PolymarketMatch.id)
                .where(PolymarketMatch.espn_id == Match.espn_id)
                .where(PolymarketMatch.market_type == "moneyline")
            )
        )
        .order_by(Match.date)
    )
    result = await session.scalars(stmt)
    return result.all()


async def insert_observation(session: AsyncSession, observation: PolymarketObservationCreate) -> int:
    """Insert one snapshot row. Every poll is a new row; nothing is deduplicated.

    Args:
        session: Open session; the caller commits.
        observation: The snapshot to append.

    Returns:
        The new row's id.
    """
    stmt = (
        insert(PolymarketObservation)
        .values(**observation.model_dump())
        .returning(PolymarketObservation.id)
    )
    result = await session.execute(stmt)
    return result.scalar_one()


async def list_markets_to_poll(
    session: AsyncSession,
    *,
    now: datetime,
    statuses: Collection[str],
    lead: timedelta,
    max_overdue: timedelta,
) -> Sequence[tuple[PolymarketMatch, Match]]:
    """Markets to snapshot now, paired with their games, earliest start first.

    Live games are always included. A `pre` game is included only when its start is between
    `now - max_overdue` and `now + lead`, so a stale `pre` game is dropped instead of polled
    forever. The caller chooses which statuses to ask for, so the pregame and live loops run
    at different rates.

    Args:
        session: Open session.
        now: The current time (timezone-aware).
        statuses: Statuses the caller wants (`pre`, `in`).
        lead: How long before the start a `pre` game is polled.
        max_overdue: How long after the scheduled start a `pre` game is still included.

    Returns:
        `(market, game)` pairs for markets that have a game in the requested statuses.
    """
    stmt = (
        select(PolymarketMatch, Match)
        .join(Match, Match.espn_id == PolymarketMatch.espn_id)
        .where(Match.status.in_(list(statuses)))
        .where(
            or_(
                Match.status == "in",
                and_(
                    Match.status == "pre",
                    Match.date <= now + lead,
                    Match.date >= now - max_overdue,
                ),
            )
        )
        .order_by(Match.date)
    )
    result = await session.execute(stmt)
    return result.all()
