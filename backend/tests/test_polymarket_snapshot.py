import json
import unittest
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import httpx

from src.client.polymarket.polymarket_client import PolymarketClient
from src.database.models import PolymarketMatch
from src.services import polymarket_snapshot
from tests.helpers import at, game, load

MARKET = load("polymarket_market_nba-phi-orl-2026-12-14.json")
GAME_MARKET = load("polymarket_market_nfl-pit-jax-2026-12-15.json")
BOOKS = load("polymarket_books_nfl-pit-jax.json")


class FakeSession:
    def __init__(self, sessions):
        self.sessions = sessions

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def commit(self):
        self.sessions.events.append("commit")
        if self.sessions.commit_error is not None:
            raise self.sessions.commit_error


class FakeSessions:
    def __init__(self, events=None):
        self.events = events if events is not None else []
        self.commit_error = None

    def __call__(self):
        return FakeSession(self)


class FakeValkey:
    def __init__(self, events=None):
        self.events = events if events is not None else []
        self.values = {}
        self.ttls = {}

    async def set(self, key, value, expiry=None):
        self.events.append(("valkey", key))
        self.values[key] = value
        self.ttls[key] = expiry


class CreateMarketsTest(unittest.IsolatedAsyncioTestCase):
    async def test_good_game_is_inserted_and_bad_games_do_not_stop_it(self):
        games = [
            game("good", "Philadelphia 76ers", "Orlando Magic", "2026-12-14 23:00", slug="nba-phi-orl-2026-12-14"),
            game("bad", "Philadelphia 76ers", "Chicago Bulls", "2026-12-14 23:00", slug="nba-bad"),
            game("empty", "A", "B", "2026-12-14 23:00", slug="nba-empty"),
        ]
        sessions = FakeSessions()
        inserted = []
        results_by_slug = {
            "nba-phi-orl-2026-12-14": MARKET,
            "nba-bad": MARKET,
            "nba-empty": [],
        }

        def handle(request):
            slug = request.url.params["slug"]
            return httpx.Response(200, json=results_by_slug[slug])

        async def insert_market(session, market):
            inserted.append(market)
            return 42

        with (
            patch.object(polymarket_snapshot, "SessionLocal", sessions),
            patch.object(
                polymarket_snapshot.polymarket,
                "list_games_needing_market",
                AsyncMock(return_value=games),
            ),
            patch.object(polymarket_snapshot.polymarket, "insert_market", insert_market),
            patch.object(
                polymarket_snapshot,
                "PolymarketClient",
                lambda: PolymarketClient(transport=httpx.MockTransport(handle)),
            ),
        ):
            results = await polymarket_snapshot.create_markets()

        self.assertEqual(results["good"], 42)
        self.assertIsInstance(results["bad"], ValueError)
        self.assertIsNone(results["empty"])
        self.assertEqual([m.espn_id for m in inserted], ["good"])
        self.assertEqual(sessions.events, ["commit"])


class SnapshotTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.market = GAME_MARKET[0]
        self.tokens = json.loads(self.market["clobTokenIds"])
        self.condition_id = self.market["conditionId"]
        self.home_token = self.tokens[0]

    def rows(self, espn_id="game", status="in"):
        match = game(
            espn_id,
            "Pittsburgh Steelers",
            "Jacksonville Jaguars",
            "2026-12-15 01:15",
            status=status,
            slug=self.market["slug"],
        )
        market = PolymarketMatch(
            id=1,
            espn_id=espn_id,
            market_type="moneyline",
            condition_id=self.condition_id,
            home_token_id=self.home_token,
            away_token_id=self.tokens[1],
            poly_game_id=1,
            poly_start=at("2026-12-15 01:15"),
            tick_size=Decimal("0.001"),
            min_order_size=Decimal(5),
            fee_rate=Decimal("0.05"),
            seconds_delay=0,
            clear_book_on_start=True,
        )
        return [(market, match)]

    async def run_snapshot(
        self, rows, *, gamma_body=None, gamma_status=200, books_body=None, books_status=200,
        sessions=None, valkey=None,
    ):
        sessions = sessions or FakeSessions()
        valkey = valkey or FakeValkey(sessions.events)
        inserted = []

        def handle(request):
            if request.url.host == "gamma-api.polymarket.com":
                if gamma_body is None:
                    return httpx.Response(gamma_status)
                return httpx.Response(gamma_status, json=gamma_body)
            if books_body is None:
                return httpx.Response(books_status)
            return httpx.Response(books_status, json=books_body)

        async def insert_observation(session, observation):
            inserted.append(observation)
            return 9 + len(inserted)

        with (
            patch.object(polymarket_snapshot, "SessionLocal", sessions),
            patch.object(
                polymarket_snapshot.polymarket,
                "list_markets_to_poll",
                AsyncMock(return_value=rows),
            ),
            patch.object(polymarket_snapshot.polymarket, "insert_observation", insert_observation),
            patch.object(
                polymarket_snapshot,
                "PolymarketClient",
                lambda: PolymarketClient(transport=httpx.MockTransport(handle)),
            ),
        ):
            results = await polymarket_snapshot.snapshot(valkey, ("in",))
        return results, inserted, sessions, valkey

    async def test_both_halves_present_inserts_one_observation_and_writes_valkey_after_commit(self):
        results, inserted, sessions, valkey = await self.run_snapshot(
            self.rows(), gamma_body=[self.market], books_body=BOOKS
        )
        self.assertEqual(results, {"game": 10})
        self.assertEqual(len(inserted), 1)
        observation = inserted[0]
        self.assertEqual(observation.market_id, 1)
        self.assertEqual(observation.status, "in")
        self.assertEqual(observation.home_price, Decimal("0.115"))
        self.assertEqual(observation.best_bid, Decimal("0.11"))
        self.assertEqual(observation.bids[0], (0.11, 127564.957477))
        self.assertEqual(sessions.events.count("commit"), 1)
        self.assertEqual(sessions.events[0], "commit")
        self.assertEqual(sessions.events[1], ("valkey", "poly:latest:game"))
        self.assertIn("poly:latest:game", valkey.values)
        self.assertEqual(valkey.values["poly:latest:game"], observation.model_dump_json())

    async def test_gamma_fails_but_book_is_saved(self):
        results, inserted, sessions, _ = await self.run_snapshot(
            self.rows(), gamma_status=500, books_body=BOOKS
        )
        self.assertEqual(results, {"game": 10})
        [observation] = inserted
        self.assertIsNone(observation.gamma_updated_at)
        self.assertIsNone(observation.home_price)
        self.assertIsNone(observation.best_bid)
        self.assertIsNone(observation.best_ask)
        self.assertIsNone(observation.spread)
        self.assertIsNone(observation.last_trade_price)
        self.assertIsNone(observation.volume)
        self.assertIsNone(observation.liquidity)
        self.assertEqual(observation.bids[0], (0.11, 127564.957477))
        self.assertEqual(sessions.events[0], "commit")
        self.assertEqual(sessions.events[1], ("valkey", "poly:latest:game"))

    async def test_books_fail_but_gamma_is_saved(self):
        results, inserted, sessions, _ = await self.run_snapshot(
            self.rows(), gamma_body=[self.market], books_status=500
        )
        self.assertEqual(results, {"game": 10})
        [observation] = inserted
        self.assertEqual(observation.home_price, Decimal("0.115"))
        self.assertEqual(observation.best_bid, Decimal("0.11"))
        self.assertIsNone(observation.book_time)
        self.assertIsNone(observation.bids)
        self.assertIsNone(observation.asks)
        self.assertIsNone(observation.bid_depth)
        self.assertIsNone(observation.ask_depth)
        self.assertEqual(sessions.events[0], "commit")
        self.assertEqual(sessions.events[1], ("valkey", "poly:latest:game"))

    async def test_both_fail_inserts_nothing_and_reports_reason(self):
        results, inserted, sessions, valkey = await self.run_snapshot(
            self.rows(), gamma_status=500, books_status=500
        )
        self.assertEqual(inserted, [])
        self.assertEqual(len(results), 1)
        self.assertIsInstance(results["game"], BaseException)
        self.assertEqual(sessions.events, ["commit"])
        self.assertEqual(valkey.values, {})

    async def test_closed_gamma_market_with_book_still_saves_book(self):
        results, inserted, _, _ = await self.run_snapshot(
            self.rows(), gamma_body=[], books_body=BOOKS
        )
        self.assertEqual(results, {"game": 10})
        [observation] = inserted
        self.assertIsNone(observation.home_price)
        self.assertIsNotNone(observation.bids)

    async def test_failed_commit_never_writes_valkey(self):
        sessions = FakeSessions()
        sessions.commit_error = RuntimeError("commit failed")
        valkey = FakeValkey(sessions.events)
        with self.assertRaises(RuntimeError):
            await self.run_snapshot(
                self.rows(), gamma_body=[self.market], books_body=BOOKS,
                sessions=sessions, valkey=valkey,
            )
        self.assertEqual(valkey.values, {})
