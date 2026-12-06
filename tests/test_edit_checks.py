"""An edit changes a copy only where a new message would be relayed."""

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from cogs.workers import modmail_handler
from core.tickets import closing
from tests.conftest import ticket_channel
from tests.helpers import World


def _after(before: MagicMock) -> MagicMock:
    after = MagicMock(spec=discord.Message)
    after.author = before.author
    return after


@pytest.fixture
def mirrored(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mirror = AsyncMock()
    monkeypatch.setattr(modmail_handler, "mirror_edit", mirror)
    return mirror


@pytest.mark.parametrize("from_user", [True, False])
async def test_an_edit_is_mirrored(
    from_user: bool, monkeypatch: pytest.MonkeyPatch, mirrored: AsyncMock
) -> None:
    world = World(ticket_channel(), monkeypatch)
    before = world.direct_message() if from_user else world.staff_message()

    await world.handler.on_message_edit(before, _after(before))

    mirrored.assert_awaited_once()


@pytest.mark.parametrize("from_user", [True, False])
async def test_a_blacklisted_author_changes_nothing(
    from_user: bool, monkeypatch: pytest.MonkeyPatch, mirrored: AsyncMock
) -> None:
    world = World(ticket_channel(), monkeypatch)
    world.blacklisted.return_value = True
    before = world.direct_message() if from_user else world.staff_message()

    await world.handler.on_message_edit(before, _after(before))

    mirrored.assert_not_awaited()


@pytest.mark.parametrize("from_user", [True, False])
async def test_a_closing_ticket_changes_nothing(
    from_user: bool, monkeypatch: pytest.MonkeyPatch, mirrored: AsyncMock
) -> None:
    channel = ticket_channel()
    world = World(channel, monkeypatch)
    before = world.direct_message() if from_user else world.staff_message()

    with closing(channel.id):
        await world.handler.on_message_edit(before, _after(before))

    mirrored.assert_not_awaited()
