"""Polymarket repositories against a real Postgres, with no network.

Skipped unless TEST_DATABASE_URL is set. Its database name must end in `_test`, and each test
works in a schema of its own that is dropped afterwards. One-time setup:

    docker compose exec db createdb -U postgres livesports_test

Then set TEST_DATABASE_URL to your DATABASE_URL with that database name and run the tests.
"""

import os
import unittest
import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.database.models import Base, PolymarketMatch, PolymarketObservation
from src.database.repositories import polymarket
from src.schemas.polymarket_matches import PolymarketMatchCreate
from src.schemas.polymarket_observation import PolymarketObservationCreate
from tests.helpers import at, game

URL = os.environ.get("TEST_DATABASE_URL", "")


def market_create(espn_id: str, condition_id: str | None = None, market_type: str = "moneyline"):
    return PolymarketMatchCreate(
        espn_id=espn_id,
        market_type=market_type,
        condition_id=condition_id or f"0x{espn_id}",
        home_token_id=f"home-{espn_id}",
        away_token_id=f"away-{espn_id}",
        poly_game_id=1,
        poly_start=at("2026-11-22 00:00"),
        tick_size=Decimal("0.01"),
        min_order_size=Decimal(5),
        fee_rate=Decimal(0),
        seconds_delay=0,
        clear_book_on_start=False,
    )


@unittest.skipUnless(URL, "set TEST_DATABASE_URL to run the Postgres tests")
class PolymarketRepositoryTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        if not (make_url(URL).database or "").endswith("_test"):
            self.fail("TEST_DATABASE_URL must name a database ending in _test")
        self.schema = f"poly_{uuid.uuid4().hex[:12]}"
        self.admin = create_async_engine(URL)
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{self.schema}"'))
        self.engine = create_async_engine(URL, connect_args={"options": f"-csearch_path={self.schema}"})
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()
        async with self.admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{self.schema}" CASCADE'))
        await self.admin.dispose()

    async def store(self, *games):
        async with self.sessions() as session:
            session.add_all(games)
            await session.commit()

    async def test_insert_market_ignores_a_repeat(self):
        await self.store(game("1", "A", "B", "2026-11-22 10:00"))
        async with self.sessions() as session:
            first = await polymarket.insert_market(session, market_create("1"))
            second = await polymarket.insert_market(session, market_create("1", condition_id="0xother"))
            await session.commit()
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        async with self.sessions() as session:
            count = await session.scalar(select(func.count()).select_from(PolymarketMatch))
        self.assertEqual(count, 1)

    async def test_list_games_needing_market_filters_and_orders(self):
        await self.store(
            game("live", "A", "B", "2026-11-22 10:00", status="in", slug="s-live"),
            game("other", "A", "B", "2026-11-22 12:30", slug="s-other"),
            game("has", "A", "B", "2026-11-22 13:00", slug="s-has"),
            game("soon", "A", "B", "2026-11-22 18:00", slug="s-soon"),
            game("late", "A", "B", "2026-11-23 18:00", slug="s-late"),
            game("unlinked", "A", "B", "2026-11-22 15:00"),
            game("post", "A", "B", "2026-11-22 01:00", status="post", slug="s-post"),
        )
        async with self.sessions() as session:
            await polymarket.insert_market(session, market_create("has"))
            await polymarket.insert_market(session, market_create("other", market_type="spread"))
            await session.commit()
        async with self.sessions() as session:
            games = await polymarket.list_games_needing_market(
                session, now=at("2026-11-22 12:00"), lead=timedelta(hours=24),
                max_overdue=timedelta(hours=1),
            )
        self.assertEqual([g.espn_id for g in games], ["live", "other", "soon"])

    async def test_insert_observation_always_adds_a_row(self):
        await self.store(game("1", "A", "B", "2026-11-22 10:00", slug="s"))
        async with self.sessions() as session:
            market_id = await polymarket.insert_market(session, market_create("1"))
            await session.commit()
        observation = PolymarketObservationCreate(
            market_id=market_id,
            status="pre",
            ingest_time=at("2026-11-22 09:00"),
            home_price=Decimal("0.5"),
            bids=[[0.49, 10.0]],
            asks=[[0.51, 12.0]],
            bid_depth=Decimal(10),
            ask_depth=Decimal(12),
        )
        async with self.sessions() as session:
            first = await polymarket.insert_observation(session, observation)
            second = await polymarket.insert_observation(session, observation)
            await session.commit()
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertNotEqual(first, second)
        async with self.sessions() as session:
            count = await session.scalar(select(func.count()).select_from(PolymarketObservation))
        self.assertEqual(count, 2)

    async def test_list_markets_to_poll_respects_status_and_lead(self):
        await self.store(
            game("pre_soon", "A", "B", "2026-11-22 12:20", slug="s-pre-soon"),
            game("pre_late", "A", "B", "2026-11-22 13:00", slug="s-pre-late"),
            game("live", "A", "B", "2026-11-22 10:00", status="in", slug="s-live"),
            game("post", "A", "B", "2026-11-22 10:00", status="post", slug="s-post"),
            game("no_market", "A", "B", "2026-11-22 12:10", slug="s-no-market"),
        )
        async with self.sessions() as session:
            for espn_id in ("pre_soon", "pre_late", "live", "post"):
                await polymarket.insert_market(session, market_create(espn_id))
            await session.commit()
        now = at("2026-11-22 12:00")
        lead = timedelta(minutes=30)
        max_overdue = timedelta(hours=1)
        async with self.sessions() as session:
            pre = await polymarket.list_markets_to_poll(
                session, now=now, statuses=("pre",), lead=lead, max_overdue=max_overdue
            )
            live = await polymarket.list_markets_to_poll(
                session, now=now, statuses=("in",), lead=lead, max_overdue=max_overdue
            )
            both = await polymarket.list_markets_to_poll(
                session, now=now, statuses=("pre", "in"), lead=lead, max_overdue=max_overdue
            )
        self.assertEqual([g.espn_id for _, g in pre], ["pre_soon"])
        self.assertEqual([g.espn_id for _, g in live], ["live"])
        self.assertEqual([g.espn_id for _, g in both], ["live", "pre_soon"])
        self.assertTrue(all(market.id and market.condition_id and market.home_token_id for market, _ in both))

    async def test_stale_pre_games_are_dropped_while_live_games_stay(self):
        await self.store(
            game("pre_old", "A", "B", "2026-11-22 10:00", slug="s-pre-old"),
            game("pre_recent", "A", "B", "2026-11-22 11:30", slug="s-pre-recent"),
            game("in_old", "A", "B", "2026-11-22 09:00", status="in", slug="s-in-old"),
        )
        now = at("2026-11-22 12:00")
        max_overdue = timedelta(hours=1)
        async with self.sessions() as session:
            needing = await polymarket.list_games_needing_market(
                session, now=now, lead=timedelta(hours=24), max_overdue=max_overdue
            )
        self.assertEqual([g.espn_id for g in needing], ["in_old", "pre_recent"])

        async with self.sessions() as session:
            for espn_id in ("pre_old", "pre_recent", "in_old"):
                await polymarket.insert_market(session, market_create(espn_id))
            await session.commit()
        async with self.sessions() as session:
            polled = await polymarket.list_markets_to_poll(
                session,
                now=now,
                statuses=("pre", "in"),
                lead=timedelta(minutes=30),
                max_overdue=max_overdue,
            )
            pre_only = await polymarket.list_markets_to_poll(
                session,
                now=now,
                statuses=("pre",),
                lead=timedelta(minutes=30),
                max_overdue=max_overdue,
            )
        self.assertEqual([g.espn_id for _, g in polled], ["in_old", "pre_recent"])
        self.assertEqual([g.espn_id for _, g in pre_only], ["pre_recent"])
