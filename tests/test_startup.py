"""Start the real bot against a stand-in for Discord on this machine."""

import asyncio
import json
import logging
from typing import final
from unittest.mock import MagicMock

import discord
import discord.gateway
import discord.http
import pytest
import yarl
from aiohttp import WSMsgType, web

import core.utils
from backend.base_db import BaseData
from core import Bot
from core.config import OWNER_IDS

BOT_USER = {
    "id": "100000000000000001",
    "username": "offline-bot",
    "discriminator": "0",
    "avatar": None,
    "bot": True,
}


def _reply(data: object) -> web.Response:
    return web.Response(
        body=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"},
    )


@final
class FakeDiscord:
    """Just enough of the API and gateway for a bot to become ready."""

    def __init__(self) -> None:
        """Start with nothing received."""
        self.status_updates = 0

    async def gateway(self, request: web.Request) -> web.WebSocketResponse:
        """Greet, answer heartbeats and send READY."""
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        await socket.send_json({"op": 10, "d": {"heartbeat_interval": 45000}})
        async for message in socket:
            if message.type is not WSMsgType.TEXT:
                continue
            op = json.loads(message.data)["op"]
            if op == 1:
                await socket.send_json({"op": 11})
            elif op == 3:
                self.status_updates += 1
            elif op == 2:
                ready = {
                    "v": 10,
                    "user": BOT_USER,
                    "guilds": [],
                    "shard": [0, 1],
                    "session_id": "offline",
                    "resume_gateway_url": f"ws://{request.host}/",
                    "application": {"id": BOT_USER["id"], "flags": 0},
                }
                await socket.send_json(
                    {"op": 0, "s": 1, "t": "READY", "d": ready}
                )
        return socket

    async def api(self, request: web.Request) -> web.Response:
        """Answer the requests made while logging in."""
        path = request.path.removeprefix("/api/v10")
        if path == "/users/@me":
            return _reply(BOT_USER)
        if path == "/oauth2/applications/@me":
            return _reply(
                {
                    "id": BOT_USER["id"],
                    "name": "offline-bot",
                    "description": "",
                    "icon": None,
                    "bot_public": False,
                    "bot_require_code_grant": False,
                    "verify_key": "offline",
                    "flags": 0,
                    "owner": BOT_USER,
                }
            )
        if path == "/gateway/bot":
            limit = {
                "total": 1000,
                "remaining": 999,
                "reset_after": 0,
                "max_concurrency": 1,
            }
            return _reply(
                {
                    "url": f"ws://{request.host}/",
                    "shards": 1,
                    "session_start_limit": limit,
                }
            )
        return _reply({})


async def serve(
    fake: FakeDiscord, monkeypatch: pytest.MonkeyPatch
) -> web.AppRunner:
    """Run the stand-in on this machine and point discord.py at it."""
    app = web.Application()
    app.router.add_get("/", fake.gateway)
    app.router.add_route("*", "/api/v10/{tail:.*}", fake.api)
    runner = web.AppRunner(app, shutdown_timeout=1)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    port = runner.addresses[0][1]
    local = f"127.0.0.1:{port}"
    monkeypatch.setattr(discord.http.Route, "BASE", f"http://{local}/api/v10")
    monkeypatch.setattr(
        discord.gateway.DiscordWebSocket,
        "DEFAULT_GATEWAY",
        yarl.URL(f"ws://{local}/"),
    )
    return runner


async def test_bot_starts_and_stays_on_this_machine(
    monkeypatch: pytest.MonkeyPatch,
    outside_lookups: list[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    fake = FakeDiscord()
    runner = await serve(fake, monkeypatch)
    monkeypatch.setattr(core.utils, "setup_logging", lambda: None)
    # It would add a log handler for the rest of the run, and on Linux it
    # leaves a file open.
    monkeypatch.setattr(discord.utils, "setup_logging", lambda: None)
    # main() assigns these; this puts them back afterwards.
    monkeypatch.setattr(BaseData, "db_connection", BaseData.db_connection)
    monkeypatch.setattr("dotenv.load_dotenv", lambda: False)
    monkeypatch.setenv("DEVELOPER_TOKEN", "offline-test-token")

    import main  # noqa: PLC0415 (reads the environment when imported)

    schemas: list[str] = []
    connection = MagicMock()

    async def execute(sql: str) -> None:
        schemas.append(sql)

    connection.execute = execute
    pool = MagicMock()
    pool.acquire.return_value.__aenter__.return_value = connection

    async def create_pool(**_: object) -> MagicMock:
        return pool

    bots: list[discord.Client] = []

    class SpyBot(Bot):
        def __init__(self, intents: discord.Intents) -> None:
            super().__init__(intents)
            bots.append(self)

    monkeypatch.setattr(main, "TOKEN", "offline-test-token")
    monkeypatch.setattr(main, "create_base_pool", create_pool)
    monkeypatch.setattr(main, "Bot", SpyBot)
    listed = list[str]()
    monkeypatch.setattr(main, "ALL_COGS", listed)
    task = asyncio.create_task(main.main())
    try:
        async with asyncio.timeout(30):
            while not (bots and bots[0].is_ready() and fake.status_updates):
                if task.done():
                    task.result()
                await asyncio.sleep(0.05)
        bot = bots[0]
        assert isinstance(bot, Bot)
        assert bot.owner_ids == set(OWNER_IDS)
        assert {
            "Error Handler",
            "ModMail Commands",
            "ModMail Handler",
            "Owner Commands",
            "Status Handler",
        } == set(bot.cogs)
        # The two core cogs are not offered by the control panel.
        assert listed == [
            "ModMail Commands",
            "ModMail Handler",
            "Owner Commands",
        ]
        assert "Loading extension: Error_Handler" in caplog.text
        assert "Loading extension: Status_Handler" in caplog.text
        assert len(schemas) == 2
        assert not outside_lookups
    finally:
        if bots:
            await bots[0].close()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await runner.cleanup()


def test_an_empty_owner_list_stops_the_bot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("core.bot.OWNER_IDS", set[int]())

    with pytest.raises(ValueError, match="OWNER_IDS"):
        Bot(intents=discord.Intents.none())
