"""The Close ticket button does what /modmail close does."""

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from core import Bot
from core.config import MODMAIL_DASHBOARD_URL, MODMAIL_STAFF_PING
from core.tickets import closing
from core.views.modmail_views import (
    CLOSE_BUTTON_ID,
    CloseTicketView,
    ConfirmClose,
)
from tests.conftest import Store, member, text_of, ticket_channel
from tests.helpers import World, button, history_message, within_limits


async def _press(
    world: World, who: MagicMock | None = None
) -> tuple[MagicMock, MagicMock]:
    """Press the header button and return the press and its answer."""
    press = world.interaction(who)
    await button(CloseTicketView(), "Close ticket").callback(press)
    return press, press.response.send_message


async def _confirm(
    world: World, view: ConfirmClose, who: MagicMock | None = None
) -> MagicMock:
    press = world.interaction(who)
    await button(view, "Confirm close").callback(press)
    return press


async def test_the_button_still_listens_after_a_restart() -> None:
    client = Bot(intents=discord.Intents.all())

    await client.setup_hook()

    [view] = client.persistent_views
    assert view.timeout is None
    assert button(view, "Close ticket").custom_id == CLOSE_BUTTON_ID


async def test_staff_confirm_in_private_before_anything_happens(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel()
    channel.history.items = [history_message("hello")]
    world = World(channel, monkeypatch)
    staff = member(3, MODMAIL_STAFF_PING)

    press, answer = await _press(world, staff)

    sent = answer.await_args.kwargs
    assert sent["ephemeral"] is True
    view = sent["view"]
    assert isinstance(view, ConfirmClose)
    within_limits(view)
    assert view.message is press.original_response.return_value
    assert not store.tickets
    assert channel.delete.await_count == 0

    confirmed = await _confirm(world, view, staff)

    assert view.is_finished()
    confirmed.response.defer.assert_awaited_once_with(thinking=True)
    assert store.texts("10") == ["hello"]
    assert channel.delete.await_count == 1
    assert "deleted in 3 seconds" in text_of(
        confirmed.followup.send.await_args.kwargs["view"]
    )
    closed = world.user.send.await_args.kwargs["view"]
    within_limits(closed)
    assert "Your modmail thread has been closed" in text_of(closed)
    link = button(closed, "View Transcript")
    assert link.url == f"{MODMAIL_DASHBOARD_URL}/dashboard/tickets/10"


@pytest.mark.parametrize(
    ("category", "roles", "busy", "reason"),
    [
        ("General", (MODMAIL_STAFF_PING,), False, "only be used in"),
        ("ModMail Tickets", (42,), False, "Only ModMail staff"),
        ("ModMail Tickets", (MODMAIL_STAFF_PING,), True, "already closing"),
    ],
)
async def test_the_button_refuses_like_the_command(  # noqa: PLR0913, PLR0917
    category: str,
    roles: tuple[int, ...],
    busy: bool,
    reason: str,
    monkeypatch: pytest.MonkeyPatch,
    store: Store,
) -> None:
    channel = ticket_channel(category=category)
    world = World(channel, monkeypatch)
    staff = member(3, *roles)
    command = world.interaction(staff)

    if busy:
        with closing(channel.id):
            _, answer = await _press(world, staff)
            await world.close(command)
    else:
        _, answer = await _press(world, staff)
        await world.close(command)

    for refused in (answer, command.response.send_message):
        sent = refused.await_args.kwargs
        assert sent["ephemeral"] is True
        assert not isinstance(sent["view"], ConfirmClose)
        assert reason in text_of(sent["view"])
    assert not store.tickets
    assert channel.delete.await_count == 0


@pytest.mark.parametrize("change", ["role", "closing", "blacklist"])
async def test_the_checks_run_again_on_confirm(
    change: str, monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel()
    world = World(channel, monkeypatch)
    staff = member(3, MODMAIL_STAFF_PING)
    _, answer = await _press(world, staff)
    view = answer.await_args.kwargs["view"]

    if change == "blacklist":
        world.blocked.return_value = True
        press = await _confirm(world, view, staff)
    elif change == "role":
        press = await _confirm(world, view, member(3))
    else:
        with closing(channel.id):
            press = await _confirm(world, view, staff)

    assert press.response.send_message.await_args.kwargs["ephemeral"] is True
    assert press.response.defer.await_count == 0
    assert not store.tickets
    assert channel.delete.await_count == 0


async def test_confirm_runs_the_shared_close_routine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routine = AsyncMock()
    monkeypatch.setattr("core.views.modmail_views.close_ticket", routine)
    world = World(ticket_channel(), monkeypatch)
    view = ConfirmClose()

    press = await _confirm(world, view)

    routine.assert_awaited_once_with(press.client, press)


async def test_a_blacklisted_person_is_not_asked_to_confirm(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    channel = ticket_channel()
    world = World(channel, monkeypatch)
    world.blocked.return_value = True

    press, answer = await _press(world, member(3, MODMAIL_STAFF_PING))
    command = world.interaction()
    await world.close(command)

    for refused in (answer, command.response.send_message):
        sent = refused.await_args.kwargs
        assert sent["ephemeral"] is True
        assert not isinstance(sent["view"], ConfirmClose)
        assert "You are blacklisted" in text_of(sent["view"])
    assert press.response.defer.await_count == 0
    assert command.response.defer.await_count == 0
    assert not store.tickets
    assert channel.delete.await_count == 0
