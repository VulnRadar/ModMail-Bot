"""The base layout: who may press, timeouts and errors."""

import logging
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from core.config import LOG_CHANNEL
from core.ui.views import BaseLayout
from tests.ui_helpers import PRESSER, accent, interaction, report, shown

SECRET = "hunter2-token and what the user wrote"  # noqa: S105


def _view(**options: object) -> BaseLayout:
    view = BaseLayout(**options)  # pyright: ignore[reportArgumentType]
    view.add_item(discord.ui.ActionRow(discord.ui.Button(label="One")))
    view.add_item(discord.ui.ActionRow(discord.ui.Select(placeholder="Two")))
    return view


def _controls(
    view: BaseLayout,
) -> list[discord.ui.Button[BaseLayout] | discord.ui.Select[BaseLayout]]:
    return [
        item
        for item in view.walk_children()
        if isinstance(item, (discord.ui.Button, discord.ui.Select))
    ]


def _disabled(view: BaseLayout) -> list[bool]:
    return [item.disabled for item in _controls(view)]


def _raise(message: str) -> None:
    raise ValueError(message)


def _failure() -> Exception:
    try:
        _raise(SECRET)
    except ValueError as error:
        return error
    raise AssertionError


async def test_without_an_author_anyone_may_press() -> None:
    press = interaction(1)

    assert await BaseLayout().interaction_check(press)
    press.response.send_message.assert_not_awaited()


async def test_with_an_author_only_that_user_may_press() -> None:
    view = BaseLayout(author=PRESSER)
    stranger = interaction(1)

    assert await view.interaction_check(interaction(PRESSER))
    assert not await view.interaction_check(stranger)

    sent = stranger.response.send_message.await_args.kwargs
    assert sent["ephemeral"] is True
    refusal = stranger.response.send_message.await_args
    assert shown(refusal) == "This interaction is not for you!"
    assert accent(refusal) == 0xFF0000


async def test_a_view_waits_three_minutes_unless_told() -> None:
    assert BaseLayout().timeout == 180
    assert BaseLayout(timeout=None).timeout is None
    assert BaseLayout().message is None


async def test_a_timeout_disables_the_controls() -> None:
    view = _view()
    view.message = MagicMock()
    view.message.edit = AsyncMock()

    await view.on_timeout()

    assert _disabled(view) == [True, True]
    view.message.edit.assert_awaited_once_with(view=view)
    assert view.is_finished()


async def test_a_view_may_stay_enabled_after_its_timeout() -> None:
    view = _view(disable_on_timeout=False)
    view.message = MagicMock()
    view.message.edit = AsyncMock()

    await view.on_timeout()

    assert _disabled(view) == [False, False]
    view.message.edit.assert_not_awaited()
    assert view.is_finished()


async def test_a_timeout_without_a_message_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    view = _view()

    await view.on_timeout()

    assert _disabled(view) == [True, True]
    assert "no message" in caplog.text
    assert view.is_finished()


def _http_error(
    kind: type[discord.HTTPException], status: int, code: int
) -> discord.HTTPException:
    response = MagicMock()
    response.status = status
    response.reason = "refused"
    return kind(response, {"code": code, "message": "refused"})


@pytest.mark.parametrize(
    ("error", "logged"),
    [
        (_http_error(discord.NotFound, 404, 10008), ""),
        (
            _http_error(discord.HTTPException, 401, 50027),
            "Invalid Webhook Token: Unable to edit the message.",
        ),
        (
            _http_error(discord.HTTPException, 400, 10008),
            "Unknown Message: The message was deleted.",
        ),
    ],
)
async def test_a_message_that_cannot_be_edited_is_let_go(
    error: discord.HTTPException,
    logged: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR)
    view = _view()
    view.message = MagicMock()
    view.message.edit = AsyncMock(side_effect=error)

    await view.on_timeout()

    assert logged in caplog.text
    assert bool(caplog.text) == bool(logged)
    assert view.is_finished()


async def test_another_edit_failure_is_raised() -> None:
    view = _view()
    view.message = MagicMock()
    view.message.edit = AsyncMock(
        side_effect=_http_error(discord.Forbidden, 403, 50001)
    )

    with pytest.raises(discord.Forbidden):
        await view.on_timeout()


@pytest.mark.parametrize("done", [False, True])
async def test_an_error_is_answered_exactly_once(
    done: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    view = _view()
    press = interaction(done=done)

    await view.on_error(press, _failure(), _controls(view)[0])

    sends = [
        *press.response.send_message.await_args_list,
        *press.followup.send.await_args_list,
    ]
    assert len(sends) == 1
    assert press.followup.send.await_count == int(done)
    assert sends[0].kwargs["ephemeral"] is True
    assert shown(sends[0]) == (
        "### \N{CROSS MARK} Sorry :(\n"
        "An unexpected error has occurred. "
        "The developers have been notified of this."
    )
    assert report(press).startswith(
        "### \N{CROSS MARK} Error caused in a view\n"
    )
    assert "Ignoring exception in view" in capsys.readouterr().err


async def test_the_view_report_says_where_but_not_what() -> None:
    view = _view()
    press = interaction()

    await view.on_error(press, _failure(), _controls(view)[0])

    text = report(press).partition("\n")[2]
    assert text.startswith("```\nError in view-\n<BaseLayout ")
    assert text.endswith("```")
    for part in (
        "Error in item-\n<Button ",
        "Author Name: someone",
        f"Author ID: {PRESSER}",
        "<class 'ValueError'>",
        "test_ui_views.py",
        "in _raise",
    ):
        assert part in text
    assert "hunter2" not in text
    assert "the user wrote" not in text
    press.client.get_channel.assert_called_once_with(LOG_CHANNEL)


async def test_a_report_is_cut_to_fit() -> None:
    view = _view()
    item = discord.ui.Button[BaseLayout](label="x")
    # A long name stands in for anything that would not fit.
    item.url = "https://example.com/" + "a" * 6000
    press = interaction()

    await view.on_error(press, _failure(), item)

    assert report(press).endswith("```")


async def test_the_log_channel_is_fetched_when_not_cached() -> None:
    view = _view()
    press = interaction()
    channel = press.client.get_channel.return_value
    press.client.get_channel.return_value = None
    press.client.fetch_channel = AsyncMock(return_value=channel)

    await view.on_error(press, _failure(), _controls(view)[0])

    press.client.fetch_channel.assert_awaited_once_with(LOG_CHANNEL)
    channel.send.assert_awaited_once()


async def test_a_log_channel_that_takes_no_messages_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    view = _view()
    press = interaction()
    press.client.get_channel.return_value = MagicMock(
        spec=discord.CategoryChannel
    )

    await view.on_error(press, _failure(), _controls(view)[0])

    assert "LOG_CHANNEL" in caplog.text
