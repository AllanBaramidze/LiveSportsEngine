"""Entry point: runs the ESPN and Polymarket polling loops until stopped.

Start it from the repo root with `uv run python -m src.main` (Postgres and Valkey must be up).
Eight independent loops run side by side. They hand work over through `matches`: the `status`
column (`pre` -> `in` -> `post`) and, for Polymarket, `poly_slug`. The only shared variable is
an event that holds linking, predictions and Polymarket work back until the first schedule run
has finished:

* daily schedule: add the next 7 days of games as `pre`;
* pre-game check: flip games that have started from `pre` to `in`;
* pregame predictions: overwrite ESPN's prediction on `pre` games starting soon;
* in-game poll: save win-probability readings for `in` games and flip finished ones to `post`;
* Polymarket link: find each live or upcoming game's Polymarket event and save its slug;
* Polymarket market: create each linked game's moneyline market row once it starts soon;
* Polymarket pregame snapshots: poll Gamma and CLOB for `pre` markets starting within 30 min;
* Polymarket live snapshots: poll Gamma and CLOB for `in` markets every 10 seconds.

This module decides *when* things run. What each step does lives in `services/espn_ingest.py`,
`services/polymarket_link.py` and `services/polymarket_snapshot.py`.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from zoneinfo import ZoneInfo

from glide import GlideClient

from src.database.database import SessionLocal, engine
from src.database.repositories import matches
from src.database.valkey import create_valkey
from src.services.espn_ingest import (
    MAX_OVERDUE,
    date_range,
    ingest_days,
    poll_in_game,
    refresh_pregame,
    refresh_statuses,
)
from src.services.polymarket_link import link_upcoming
from src.services.polymarket_snapshot import create_markets, snapshot

# Seconds to wait between runs of each loop (the wait starts after a run finishes).
POLL_ONCE_DAY = 86400  # daily schedule: 24 h
POLL_SECONDS_INGAME = 10  # in-game poll
POLL_PREGAME = 60  # pre-game check
POLL_LINKS = 600  # Polymarket link: picks up late listings and retries after an outage
POLL_PREDICTIONS = 600  # pregame predictions: 10 min
POLL_MARKETS = 600  # Polymarket market rows: retries a failed fetch without hammering Gamma
POLL_SNAPSHOTS_PREGAME = 60  # Polymarket pregame snapshots: 1 min
POLL_SNAPSHOTS_LIVE = 10  # Polymarket live snapshots: 10 s
PREDICTION_WINDOW = timedelta(hours=8)  # only games starting this soon get predictions
# ESPN's `dates=` follows the US Eastern calendar, so "today" must too,
# whatever timezone this machine (or a future server) is in.
ESPN_TZ = ZoneInfo("America/New_York")

log = logging.getLogger(__name__)


async def run_once_daily(schedule_ready: asyncio.Event) -> None:
    """Upsert the schedule for today and the next 6 days (7 days, US Eastern).

    The whole window is re-fetched on every run rather than only the newest day, so changed
    start times reach games already stored. Failures are logged per league; one league failing
    doesn't stop the others.

    Args:
        schedule_ready: Set when the run ends, even if it failed, to let linking and
            predictions start.
    """

    today = datetime.now(ESPN_TZ).date()  # is today's date
    week = date_range(today, today + timedelta(days=6))  # marks the 7-day gap

    try:
        results = await ingest_days(week)
    finally:
        schedule_ready.set()  # also on failure: games already stored can still be linked
    for league, result in results.items():
        if isinstance(result, BaseException):
            log.error("[%s] ingest failed: %r", league, result)
        else:
            log.info("[%s] upserted %d games", league, result)


async def query_pre() -> None:
    """Find `pre` games that are about to start (or just have) and refresh their state.

    A game is due from 1 minute before its start until 1 hour after it. The database session
    is closed before ESPN is called, so no connection is held open during the network requests.
    A game ESPN reports as `in` is saved as `in`, which hands it to the in-game poll.
    """
    log.info("Querying pre games")
    now = datetime.now(ESPN_TZ)
    async with SessionLocal() as session:
        games = await matches.list_due_pregame(
            session, now=now, lead=timedelta(minutes=1), max_overdue=MAX_OVERDUE)
    if not games:
        log.info("No games found")
        return

    changes = await refresh_statuses(games)
    for espn_id, result in changes.items():
        if isinstance(result, BaseException):
            log.error("[%s] status check failed: %r", espn_id, result)
        else:
            log.info("[%s] stats -> %s", espn_id, result)

async def query_predictions(schedule_ready: asyncio.Event) -> None:
    """Save the latest pregame prediction for each `pre` game starting within the window.

    Games further away than `PREDICTION_WINDOW`, or past their scheduled start, are skipped, so
    a game keeps the last prediction saved for it. Failures are logged per game.

    Args:
        schedule_ready: Waited on, so a fresh database has games before the first run.
    """
    await schedule_ready.wait()
    log.info("Querying pregame predictions")
    now = datetime.now(UTC)
    async with SessionLocal() as session:
        games = await matches.list_due_pregame(
            session, now=now, lead=PREDICTION_WINDOW, max_overdue=timedelta(0)
        )
        if not games:
            log.info("No games found for predictions")
            return

    results = await refresh_pregame(games)
    failed = 0
    for espn_id, result in results.items():
        if isinstance(result, BaseException):
            failed += 1
            log.error("[%s] prediction failed: %r", espn_id, result)
    log.info("Saved %d of %d predictions", len(results) - failed, len(results))

async def query_ingame(valkey: GlideClient) -> None:
    """Poll every live game and save its new or edited win-probability readings.

    Args:
        valkey: Connected Valkey client; holds each game's last reading count.
    """
    log.info("Querying ingame games")
    async with SessionLocal() as session:
        games = await matches.list_in_progress(session)
    if not games:
        log.info("No games found")
        return

    results = await poll_in_game(games, valkey)

    for espn_id, result in results.items():
        if isinstance(result, BaseException):
            log.error("[%s] in-game poll failed: %r", espn_id, result)
            continue
        log.info("[%s] %d new rows, count %d", espn_id, result["new_rows"], result["count"])
        if result["state"] == "post":
            log.info("[%s] game over -> post", espn_id)



async def query_links(schedule_ready: asyncio.Event, warned: set[str]) -> None:
    """Link live and upcoming games to Polymarket, and warn about games close to starting without one.

    Args:
        schedule_ready: Waited on, so a fresh database has games before the first run.
        warned: Games already warned about, so each is logged once and not every 10 minutes.
    """
    await schedule_ready.wait()
    results = await link_upcoming()
    soon = datetime.now(UTC) + timedelta(days=1)
    for league, result in results.items():
        if isinstance(result, BaseException):
            log.error("[%s] Polymarket link failed: %r", league, result)
            continue
        if result.changes:
            log.info("[%s] %d Polymarket links changed", league, len(result.changes))
        for game in result.unlinked:
            if game.status != "post" and game.date <= soon and game.espn_id not in warned:
                warned.add(game.espn_id)
                log.warning("[%s] no Polymarket link: %s", game.espn_id, game.matchup)


async def query_markets(schedule_ready: asyncio.Event) -> None:
    """Create the moneyline market row for linked games starting within 24 hours.

    Args:
        schedule_ready: Waited on, so a fresh database has games before the first run.
    """
    await schedule_ready.wait()
    log.info("Querying Polymarket markets")
    results = await create_markets()
    failed = 0
    created = 0
    for espn_id, result in results.items():
        if isinstance(result, BaseException):
            failed += 1
            log.error("[%s] Polymarket market failed: %r", espn_id, result)
        elif result is not None:
            created += 1
    log.info("Created %d of %d Polymarket markets, %d failed", created, len(results), failed)


async def query_snapshots_pregame(schedule_ready: asyncio.Event, valkey: GlideClient) -> None:
    """Record pregame Polymarket snapshots for `pre` markets starting within 30 minutes.

    Args:
        schedule_ready: Waited on, so a fresh database has games before the first run.
        valkey: Connected Valkey client holding each game's latest Polymarket observation.
    """
    await schedule_ready.wait()
    results = await snapshot(valkey, ("pre",))
    failed = 0
    for espn_id, result in results.items():
        if isinstance(result, BaseException):
            failed += 1
            log.error("[%s] Polymarket pregame snapshot failed: %r", espn_id, result)
    if results:
        log.info("Saved %d of %d pregame Polymarket snapshots", len(results) - failed, len(results))


async def query_snapshots_live(schedule_ready: asyncio.Event, valkey: GlideClient) -> None:
    """Record live Polymarket snapshots for every `in` market.

    Args:
        schedule_ready: Waited on, so a fresh database has games before the first run.
        valkey: Connected Valkey client holding each game's latest Polymarket observation.
    """
    await schedule_ready.wait()
    results = await snapshot(valkey, ("in",))
    failed = 0
    for espn_id, result in results.items():
        if isinstance(result, BaseException):
            failed += 1
            log.error("[%s] Polymarket live snapshot failed: %r", espn_id, result)
    if results:
        log.info("Saved %d of %d live Polymarket snapshots", len(results) - failed, len(results))


async def every(seconds: int, name: str, job: Callable[[], Awaitable[None]]) -> None:
    """Run `job` forever: run it, wait `seconds`, repeat.

    The first run happens immediately. An exception inside `job` is logged and the loop carries
    on, so one bad run never kills the poller. Because the wait begins after the job finishes,
    the real period is `seconds` plus the job's own running time.

    Args:
        seconds: Wait between the end of one run and the start of the next.
        name: Label for the loop (currently unused in log messages).
        job: Zero-argument coroutine function; use `functools.partial` to bind arguments.
    """
    while True:
        try:
            await job()
        except Exception:
            log.exception("Exception occurred")
        await asyncio.sleep(seconds)


async def main() -> None:
    """Connect to Valkey, run the eight loops together, and clean up on exit.

    The loops run inside an `asyncio.TaskGroup`: if one raises an unhandled error the others
    are cancelled too. The Valkey client and the database engine are always closed afterwards.
    """
    log.info("Daily schedule every: %ds, pre-game check every %ds", POLL_ONCE_DAY, POLL_PREGAME)
    valkey = await create_valkey()
    schedule_ready = asyncio.Event()
    try:
        async with asyncio.TaskGroup() as tg:
            tg.create_task(every(POLL_ONCE_DAY, "daily schedule", partial(run_once_daily, schedule_ready)))
            tg.create_task(every(POLL_PREGAME, "pregame check", query_pre))
            tg.create_task(every(POLL_PREDICTIONS, "predictions", partial(query_predictions, schedule_ready)))
            tg.create_task(every(POLL_SECONDS_INGAME, "ingame check", partial(query_ingame, valkey)))
            tg.create_task(every(POLL_LINKS, "polymarket link", partial(query_links, schedule_ready, set())))
            tg.create_task(every(POLL_MARKETS, "polymarket markets", partial(query_markets, schedule_ready)))
            tg.create_task(
                every(
                    POLL_SNAPSHOTS_PREGAME,
                    "polymarket pregame snapshots",
                    partial(query_snapshots_pregame, schedule_ready, valkey),
                )
            )
            tg.create_task(
                every(
                    POLL_SNAPSHOTS_LIVE,
                    "polymarket live snapshots",
                    partial(query_snapshots_live, schedule_ready, valkey),
                )
            )
    finally:
        await valkey.close()
        await engine.dispose()

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # hide a log line per request
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Stopped")
