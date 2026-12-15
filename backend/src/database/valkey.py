"""Valkey connection, per-game reading counts, and each game's latest Polymarket price.

The client is created inside `main()` (creating it is async: it connects right away)
and passed into every function here, the same way repositories take a session.
"""

from glide import (
    ExpirySet,
    ExpiryType,
    GlideClient,
    GlideClientConfiguration,
    NodeAddress,
)

from src.config import settings
from src.schemas.polymarket_observation import PolymarketObservationCreate

LATEST_PRICE_TTL = 300


def reading_count_key(espn_id: str) -> str:
    """Valkey key holding one game's ESPN reading count, e.g. `espn:reading_count:401872952`."""
    return f"espn:reading_count:{espn_id}"


async def create_valkey() -> GlideClient:
    """Connect to Valkey. The caller closes it with `await client.close()`."""
    config = GlideClientConfiguration([NodeAddress(settings.valkey_host, settings.valkey_port)])
    return await GlideClient.create(config)


async def get_reading_count(client: GlideClient, espn_id: str) -> int | None:
    """Last saved reading count for a game, or None if there isn't one yet."""
    raw = await client.get(reading_count_key(espn_id))
    return int(raw) if raw is not None else None


async def set_reading_count(client: GlideClient, espn_id: str, count: int) -> None:
    """Save a game's reading count. Valkey stores strings, so the int is converted."""
    await client.set(reading_count_key(espn_id), str(count))


async def delete_reading_count(client: GlideClient, espn_id: str) -> None:
    """Forget a game's reading count (used once the game is finished). Missing keys are fine."""
    await client.delete([reading_count_key(espn_id)])


def latest_price_key(espn_id: str) -> str:
    """Valkey key holding one game's latest Polymarket observation, e.g. `poly:latest:401872952`."""
    return f"poly:latest:{espn_id}"


async def set_latest_price(
    client: GlideClient,
    espn_id: str,
    observation: PolymarketObservationCreate,
    ttl_seconds: int = LATEST_PRICE_TTL,
) -> None:
    """Save a game's latest Polymarket observation as JSON, expiring after `ttl_seconds`.

    The expiry is what forgets a price after a game ends or polling stops, so no cleanup
    job is needed.
    """
    await client.set(
        latest_price_key(espn_id),
        observation.model_dump_json(),
        expiry=ExpirySet(ExpiryType.SEC, ttl_seconds),
    )


async def get_latest_price(client: GlideClient, espn_id: str) -> str | None:
    """Latest saved Polymarket observation JSON for a game, or `None` if it expired or never existed."""
    raw = await client.get(latest_price_key(espn_id))
    if raw is None:
        return None
    return raw.decode() if isinstance(raw, bytes) else raw