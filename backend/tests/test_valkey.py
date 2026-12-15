import unittest
from datetime import UTC, datetime
from decimal import Decimal

from glide import ExpirySet, ExpiryType

from src.database import valkey
from src.schemas.polymarket_observation import PolymarketObservationCreate


class FakeValkey:
    def __init__(self):
        self.values = {}
        self.expiry = {}

    async def set(self, key, value, expiry=None):
        self.values[key] = value
        self.expiry[key] = expiry

    async def get(self, key):
        value = self.values.get(key)
        return value.encode() if isinstance(value, str) else value


class LatestPriceTest(unittest.IsolatedAsyncioTestCase):
    def observation(self):
        return PolymarketObservationCreate(
            market_id=1,
            status="in",
            ingest_time=datetime(2026, 12, 15, 3, 0, tzinfo=UTC),
            home_price=Decimal("0.6"),
            best_bid=Decimal("0.59"),
            best_ask=Decimal("0.61"),
        )

    async def test_key(self):
        self.assertEqual(valkey.latest_price_key("401872952"), "poly:latest:401872952")

    async def test_set_stores_json_with_expiry_and_get_reads_it(self):
        client = FakeValkey()
        observation = self.observation()
        await valkey.set_latest_price(client, "401", observation, ttl_seconds=120)
        key = "poly:latest:401"
        self.assertEqual(client.values[key], observation.model_dump_json())
        self.assertEqual(client.expiry[key], ExpirySet(ExpiryType.SEC, 120))
        self.assertEqual(await valkey.get_latest_price(client, "401"), observation.model_dump_json())

    async def test_default_ttl_is_300_seconds(self):
        client = FakeValkey()
        await valkey.set_latest_price(client, "401", self.observation())
        self.assertEqual(client.expiry["poly:latest:401"], ExpirySet(ExpiryType.SEC, 300))

    async def test_missing_key_returns_none(self):
        self.assertIsNone(await valkey.get_latest_price(FakeValkey(), "401"))
