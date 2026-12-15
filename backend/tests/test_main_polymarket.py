import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from src import main


class MarketLoopTest(unittest.IsolatedAsyncioTestCase):
    async def test_waits_for_the_first_schedule_run(self):
        ready = asyncio.Event()
        with patch.object(main, "create_markets", AsyncMock(return_value={})) as create:
            task = asyncio.create_task(main.query_markets(ready))
            await asyncio.sleep(0)
            create.assert_not_awaited()
            ready.set()
            await task
            create.assert_awaited_once()

    async def test_logs_each_error_and_counts_created_markets(self):
        ready = asyncio.Event()
        ready.set()
        results = {"ok": 5, "missing": None, "bad": RuntimeError("boom")}
        with (
            patch.object(main, "create_markets", AsyncMock(return_value=results)),
            self.assertLogs(main.log) as logs,
        ):
            await main.query_markets(ready)
        self.assertEqual(sum("Polymarket market failed" in line for line in logs.output), 1)
        self.assertTrue(any("Created 1 of 3 Polymarket markets, 1 failed" in line for line in logs.output))


class SnapshotLoopTest(unittest.IsolatedAsyncioTestCase):
    async def test_pregame_snapshot_waits_and_requests_pre_markets(self):
        ready = asyncio.Event()
        valkey = object()
        mock = AsyncMock(return_value={"ok": 5, "bad": RuntimeError("boom")})
        with patch.object(main, "snapshot", mock):
            task = asyncio.create_task(main.query_snapshots_pregame(ready, valkey))
            await asyncio.sleep(0)
            mock.assert_not_awaited()
            ready.set()
            await task
        mock.assert_awaited_once_with(valkey, ("pre",))

    async def test_pregame_snapshot_logs_per_game_errors(self):
        ready = asyncio.Event()
        ready.set()
        results = {"ok": 5, "bad": RuntimeError("boom")}
        with (
            patch.object(main, "snapshot", AsyncMock(return_value=results)),
            self.assertLogs(main.log) as logs,
        ):
            await main.query_snapshots_pregame(ready, object())
        self.assertEqual(sum("Polymarket pregame snapshot failed" in line for line in logs.output), 1)
        self.assertTrue(any("bad" in line for line in logs.output))
        self.assertTrue(any("Saved 1 of 2 pregame" in line for line in logs.output))

    async def test_live_snapshot_waits_and_requests_in_markets(self):
        ready = asyncio.Event()
        valkey = object()
        mock = AsyncMock(return_value={"ok": 5, "bad": RuntimeError("boom")})
        with (
            patch.object(main, "snapshot", mock),
            self.assertLogs(main.log) as logs,
        ):
            task = asyncio.create_task(main.query_snapshots_live(ready, valkey))
            await asyncio.sleep(0)
            mock.assert_not_awaited()
            ready.set()
            await task
        mock.assert_awaited_once_with(valkey, ("in",))
        self.assertEqual(sum("Polymarket live snapshot failed" in line for line in logs.output), 1)
        self.assertTrue(any("Saved 1 of 2 live" in line for line in logs.output))
