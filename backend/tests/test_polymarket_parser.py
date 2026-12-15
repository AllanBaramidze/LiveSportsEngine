import copy
import json
import unittest
from datetime import UTC, datetime
from decimal import Decimal

from src.client.polymarket.parser import (
    parse_book,
    parse_games,
    parse_gamma_snapshot,
    parse_market,
)
from tests.helpers import at, load, real_events

NIGHT = "nfl-min-sf-2026-11-23"
MARKET = "polymarket_market_nba-phi-orl-2026-12-14.json"
GAME_MARKET = "polymarket_market_nfl-pit-jax-2026-12-15.json"
BOOKS = "polymarket_books_nfl-pit-jax.json"
AWAY, HOME = "Philadelphia 76ers", "Orlando Magic"


class ParseGamesTest(unittest.TestCase):
    def broken(self, **changes):
        event = copy.deepcopy(real_events(NIGHT)[0])
        event.update(changes)
        return event

    def test_reads_slug_teams_and_start(self):
        [parsed] = parse_games(real_events(NIGHT))
        self.assertEqual(parsed.slug, NIGHT)
        self.assertEqual(parsed.away_team, "Minnesota Vikings")
        self.assertEqual(parsed.home_team, "San Francisco 49ers")
        self.assertEqual(parsed.start, at("2026-11-23 01:20"))

    def test_child_events_are_not_games(self):
        events = real_events(NIGHT, f"{NIGHT}-player-props", f"{NIGHT}-first-td-scorer")
        self.assertEqual([g.slug for g in parse_games(events)], [NIGHT])

    def test_home_and_away_come_from_ordering_not_position(self):
        teams = real_events(NIGHT)[0]["teams"][::-1]
        [parsed] = parse_games([self.broken(teams=teams)])
        self.assertEqual((parsed.away_team, parsed.home_team), ("Minnesota Vikings", "San Francisco 49ers"))

    def test_an_event_repeated_across_pages_counts_once(self):
        self.assertEqual(len(parse_games(real_events(NIGHT, NIGHT))), 1)

    def test_event_without_a_game_id_still_counts(self):
        # 81 real NFL games in 2025 had no gameId.
        self.assertEqual(len(parse_games([self.broken(gameId=None)])), 1)

    def test_closed_event_still_counts(self):
        self.assertEqual(len(parse_games([self.broken(closed=True)])), 1)

    def test_unusable_events_are_skipped_without_losing_the_good_one(self):
        vikings, niners = real_events(NIGHT)[0]["teams"]
        cases = {
            "no slug": {"slug": None},
            "empty slug": {"slug": ""},
            "no start": {"startTime": None},
            "start is not a date": {"startTime": "soon"},
            "start has no timezone": {"startTime": "2026-11-23T01:20:00"},
            "teams is null": {"teams": None},
            "one team": {"teams": [vikings]},
            "three teams": {"teams": [vikings, niners, niners]},
            "no ordering": {"teams": [{"name": "A"}, {"name": "B"}]},
            "both home": {"teams": [niners, niners]},
            "blank name": {"teams": [vikings, {"name": "", "ordering": "home"}]},
        }
        good = real_events("nfl-mia-buf-2026-11-22")[0]
        for label, changes in cases.items():
            with self.subTest(label):
                games = parse_games([self.broken(**changes), good])
                self.assertEqual([g.slug for g in games], ["nfl-mia-buf-2026-11-22"])


class ParseMarketTest(unittest.TestCase):
    def setUp(self):
        self.fixture = load(MARKET)

    def parse(self, markets=None, home=HOME, away=AWAY):
        if markets is None:
            markets = copy.deepcopy(self.fixture)
        return parse_market(markets, "espn-1", home, away)

    def test_home_listed_second(self):
        tokens = json.loads(self.fixture[0]["clobTokenIds"])
        parsed = self.parse()
        self.assertEqual(parsed.home_token_id, tokens[1])
        self.assertEqual(parsed.away_token_id, tokens[0])

    def test_home_listed_first_gives_the_same_tokens(self):
        market = copy.deepcopy(self.fixture[0])
        market["outcomes"] = json.dumps(list(reversed(json.loads(market["outcomes"]))))
        market["clobTokenIds"] = json.dumps(list(reversed(json.loads(market["clobTokenIds"]))))
        listed_first = self.parse([market])
        listed_second = self.parse()
        self.assertEqual(listed_first.home_token_id, listed_second.home_token_id)
        self.assertEqual(listed_first.away_token_id, listed_second.away_token_id)

    def test_empty_list_returns_none(self):
        self.assertIsNone(self.parse([]))

    def test_closed_market_returns_none(self):
        market = copy.deepcopy(self.fixture[0])
        market["closed"] = True
        self.assertIsNone(self.parse([market]))

    def test_market_without_order_book_returns_none(self):
        market = copy.deepcopy(self.fixture[0])
        market["enableOrderBook"] = False
        self.assertIsNone(self.parse([market]))

    def test_unknown_team_raises(self):
        with self.assertRaises(ValueError):
            self.parse(home="Chicago Bulls")

    def test_field_mapping(self):
        parsed = self.parse()
        self.assertEqual(parsed.tick_size, Decimal("0.001"))

    def test_fee_rate_is_zero_when_fees_disabled(self):
        market = copy.deepcopy(self.fixture[0])
        market["feesEnabled"] = False
        self.assertEqual(self.parse([market]).fee_rate, Decimal(0))

    def test_missing_events_leaves_game_id_and_start_none(self):
        market = copy.deepcopy(self.fixture[0])
        market["events"] = None
        parsed = self.parse([market])
        self.assertIsNone(parsed.poly_game_id)
        self.assertIsNone(parsed.poly_start)


class ParseGammaSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.market = load(GAME_MARKET)[0]
        self.tokens = json.loads(self.market["clobTokenIds"])

    def test_home_first_copies_gamma_fields(self):
        snap = parse_gamma_snapshot(self.market, self.tokens[0])
        self.assertEqual(snap["home_price"], Decimal("0.115"))
        self.assertEqual(snap["best_bid"], Decimal("0.11"))
        self.assertEqual(snap["best_ask"], Decimal("0.12"))
        self.assertEqual(snap["last_trade_price"], Decimal("0.13"))
        self.assertEqual(snap["spread"], Decimal("0.01"))
        self.assertEqual(snap["volume"], Decimal("1053061.737054"))
        self.assertEqual(snap["liquidity"], Decimal("495649.06121919"))
        self.assertEqual(snap["gamma_updated_at"], datetime(2026, 12, 15, 3, 3, 29, 822713, tzinfo=UTC))

    def test_home_second_flips_bid_ask_and_last_trade(self):
        snap = parse_gamma_snapshot(self.market, self.tokens[1])
        self.assertEqual(snap["home_price"], Decimal("0.885"))
        self.assertEqual(snap["best_bid"], Decimal(1) - Decimal("0.12"))
        self.assertEqual(snap["best_ask"], Decimal(1) - Decimal("0.11"))
        self.assertEqual(snap["last_trade_price"], Decimal(1) - Decimal("0.13"))
        self.assertEqual(snap["spread"], Decimal("0.01"))
        self.assertEqual(snap["volume"], Decimal("1053061.737054"))
        self.assertEqual(snap["liquidity"], Decimal("495649.06121919"))

    def test_missing_best_bid_flips_to_none_ask(self):
        market = copy.deepcopy(self.market)
        market["bestBid"] = None
        snap = parse_gamma_snapshot(market, self.tokens[1])
        self.assertEqual(snap["best_bid"], Decimal("0.88"))
        self.assertIsNone(snap["best_ask"])

    def test_token_mismatch_raises(self):
        with self.assertRaises(ValueError):
            parse_gamma_snapshot(self.market, "not-a-token")


class ParseBookTest(unittest.TestCase):
    def setUp(self):
        self.book = load(BOOKS)[0]

    def test_sorts_best_first_and_keeps_top_ten(self):
        parsed = parse_book(self.book)
        self.assertEqual(parsed["bids"][0], [0.11, 127564.957477])
        self.assertEqual(parsed["asks"][0], [0.12, 65545.236666])
        self.assertEqual(len(parsed["bids"]), 10)
        self.assertEqual(len(parsed["asks"]), 10)
        bid_prices = [price for price, _ in parsed["bids"]]
        ask_prices = [price for price, _ in parsed["asks"]]
        self.assertEqual(bid_prices, sorted(bid_prices, reverse=True))
        self.assertEqual(ask_prices, sorted(ask_prices))

    def test_depth_sums_stored_levels(self):
        parsed = parse_book(self.book)
        expected_bid = sum((Decimal(str(size)) for _, size in parsed["bids"]), Decimal(0))
        expected_ask = sum((Decimal(str(size)) for _, size in parsed["asks"]), Decimal(0))
        self.assertEqual(parsed["bid_depth"], expected_bid)
        self.assertEqual(parsed["ask_depth"], expected_ask)

    def test_book_time_is_exact_to_the_millisecond(self):
        parsed = parse_book(self.book)
        self.assertEqual(parsed["book_time"], datetime(2026, 12, 15, 3, 8, 1, 48000, tzinfo=UTC))

    def test_input_order_does_not_matter(self):
        reversed_book = copy.deepcopy(self.book)
        reversed_book["bids"] = list(reversed(reversed_book["bids"]))
        reversed_book["asks"] = list(reversed(reversed_book["asks"]))
        self.assertEqual(parse_book(reversed_book), parse_book(self.book))

    def test_empty_book_is_a_real_zero_reading(self):
        empty = copy.deepcopy(self.book)
        empty["bids"] = []
        empty["asks"] = []
        parsed = parse_book(empty)
        self.assertEqual(parsed["bids"], [])
        self.assertEqual(parsed["asks"], [])
        self.assertEqual(parsed["bid_depth"], Decimal(0))
        self.assertEqual(parsed["ask_depth"], Decimal(0))
        self.assertEqual(parsed["book_time"], datetime(2026, 12, 15, 3, 8, 1, 48000, tzinfo=UTC))
