"""A blacklisted user is told, but not for every message."""

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from cogs.workers import modmail_handler
from tests.conftest import member


async def _send(
    handler: modmail_handler.ModMailHandler, user: int
) -> MagicMock:
    message = MagicMock(spec=discord.Message)
    message.author = member(user)
    message.author.send = AsyncMock()
    message.channel = MagicMock(spec=discord.DMChannel)
    await handler.on_message(message)
    return message.author.send


async def test_a_run_of_messages_draws_one_notice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        modmail_handler, "is_blacklisted_message", AsyncMock(return_value=True)
    )
    monkeypatch.setattr("core.cooldown.cooldown_data", {"users": {}})
    handler = modmail_handler.ModMailHandler(MagicMock())

    first, second = await _send(handler, 5), await _send(handler, 5)
    other = await _send(handler, 6)

    first.assert_awaited_once()
    second.assert_not_awaited()
    other.assert_awaited_once()
