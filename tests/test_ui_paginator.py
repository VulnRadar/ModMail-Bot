"""The page buttons of the two blacklist lists."""

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from core.ui.paginator import PageJumpModal, Paginator
from tests.helpers import within_limits
from tests.ui_helpers import interaction, report, shown


def _pages(count: int) -> list[str]:
    return [str(number) for number in range(count)]


async def _started(count: int = 3) -> tuple[Paginator, MagicMock]:
    # Both commands defer before they page.
    command = interaction(done=True)
    paginator = Paginator(command, _pages(count))
    await paginator.start()
    return paginator, command


def _buttons(paginator: Paginator) -> list[discord.ui.Button[Paginator]]:
    return [
        item
        for item in paginator.walk_children()
        if isinstance(item, discord.ui.Button)
    ]


async def _press(paginator: Paginator, index: int) -> MagicMock:
    press = interaction()
    assert await paginator.interaction_check(press)
    await _buttons(paginator)[index].callback(press)
    return press


def _shown(press: MagicMock) -> str:
    # The list is private, so only the press's own answer can edit it.
    press.edit_original_response.assert_awaited_once()
    press.followup.edit_message.assert_not_awaited()
    return shown(press.edit_original_response.await_args)


async def test_the_controls_are_the_same_five_buttons() -> None:
    paginator, _ = await _started()

    buttons = _buttons(paginator)
    assert [str(b.emoji) if b.emoji else b.label for b in buttons] == [
        "\N{BLACK LEFT-POINTING DOUBLE TRIANGLE}",
        "\N{LEFTWARDS BLACK ARROW}\N{VARIATION SELECTOR-16}",
        "1 / 3",
        "\N{BLACK RIGHTWARDS ARROW}\N{VARIATION SELECTOR-16}",
        "\N{BLACK RIGHT-POINTING DOUBLE TRIANGLE}",
    ]
    blue = discord.ButtonStyle.blurple
    assert [b.style for b in buttons] == [
        blue,
        blue,
        discord.ButtonStyle.gray,
        blue,
        blue,
    ]
    assert not any(b.disabled for b in buttons)
    (row,) = [
        item
        for item in paginator.walk_children()
        if isinstance(item, discord.ui.ActionRow)
    ]
    assert row.children == buttons
    assert paginator.timeout == 180
    within_limits(paginator)


async def test_the_first_page_answers_the_deferred_command() -> None:
    paginator, command = await _started()

    command.followup.send.assert_awaited_once()
    sent = command.followup.send.await_args.kwargs
    assert sent["view"] is paginator
    assert shown(command.followup.send.await_args) == "0"
    assert sent["ephemeral"] is True
    assert paginator.message is command.original_response.return_value


async def test_one_page_disables_every_button() -> None:
    paginator, _ = await _started(1)

    assert [b.disabled for b in _buttons(paginator)] == [True] * 5
    assert _buttons(paginator)[2].label == "1 / 1"


async def test_no_pages_are_refused() -> None:
    with pytest.raises(ValueError, match="page"):
        Paginator(interaction(), [])


@pytest.mark.parametrize(
    ("presses", "page"),
    [
        ([3], 1),
        ([1], 2),
        ([4], 2),
        ([4, 0], 0),
        ([4, 3], 0),
        ([3, 1], 0),
    ],
)
async def test_the_arrows_move_and_wrap(presses: list[int], page: int) -> None:
    paginator, _ = await _started()
    *before, final_press = presses
    for index in before:
        await _press(paginator, index)

    press = await _press(paginator, final_press)

    press.response.defer.assert_awaited_once()
    assert _shown(press) == str(page)
    assert _buttons(paginator)[2].label == f"{page + 1} / 3"
    sent = press.edit_original_response.await_args.kwargs
    assert sent["view"] is paginator


async def test_only_the_person_who_asked_may_page_it() -> None:
    paginator, command = await _started()

    assert await paginator.interaction_check(interaction(command.user.id))
    other = interaction(2)
    assert not await paginator.interaction_check(other)
    other.edit_original_response.assert_not_awaited()


async def test_a_timeout_disables_the_buttons() -> None:
    paginator, command = await _started()
    command.original_response.return_value.edit = AsyncMock()

    await paginator.on_timeout()

    assert all(b.disabled for b in _buttons(paginator))
    paginator.message.edit.assert_awaited_once_with(view=paginator)  # pyright: ignore[reportOptionalMemberAccess, reportAttributeAccessIssue]


async def _jump(
    paginator: Paginator, typed: str, monkeypatch: pytest.MonkeyPatch
) -> MagicMock:
    opened = await _press(paginator, 2)
    modal = opened.response.send_modal.await_args.args[0]
    assert isinstance(modal, PageJumpModal)
    monkeypatch.setattr(
        discord.ui.TextInput, "value", property(lambda _: typed)
    )
    submit = interaction()
    await modal.on_submit(submit)
    submit.response.defer.assert_awaited_once()
    return submit


async def test_the_number_button_asks_for_a_page() -> None:
    paginator, _ = await _started()

    press = await _press(paginator, 2)

    press.response.defer.assert_not_awaited()
    modal = press.response.send_modal.await_args.args[0]
    assert modal.title == "Jump to Page"
    assert modal.timeout is None
    (field,) = [item.to_component_dict() for item in modal.children]
    assert field["label"] == "Enter the page number you want to jump to"
    assert field["placeholder"] == "1 - 3"
    assert (field["min_length"], field["max_length"]) == (1, 100)
    assert field["style"] == discord.TextStyle.short.value


async def test_a_typed_page_number_is_shown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paginator, _ = await _started()

    submit = await _jump(paginator, "3", monkeypatch)

    assert _shown(submit) == "2"
    assert _buttons(paginator)[2].label == "3 / 3"


@pytest.mark.parametrize(
    ("typed", "answer"),
    [
        ("two", "Please enter an integer."),
        ("-1", "Please enter an integer."),
        ("\N{SUPERSCRIPT TWO}", "Please enter an integer."),
        ("0", "Invalid page number! Please enter a number from 1 - 3"),
        ("4", "Invalid page number! Please enter a number from 1 - 3"),
    ],
)
async def test_a_wrong_page_number_is_explained_in_private(
    typed: str, answer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    paginator, _ = await _started()

    submit = await _jump(paginator, typed, monkeypatch)

    submit.edit_original_response.assert_not_awaited()
    sent = submit.followup.send.await_args.kwargs
    assert sent["ephemeral"] is True
    assert shown(submit.followup.send.await_args) == answer
    assert paginator.current_page == 0


async def test_a_failed_jump_is_answered_once_and_reported() -> None:
    paginator, _ = await _started()
    modal = PageJumpModal(paginator)
    submit = interaction(done=True)

    await modal.on_error(submit, ValueError("what the user typed"))

    submit.response.send_message.assert_not_awaited()
    submit.followup.send.assert_awaited_once()
    assert submit.followup.send.await_args.kwargs["ephemeral"] is True
    apology = shown(submit.followup.send.await_args)
    assert apology.startswith("### \N{CROSS MARK} Sorry :(\n")
    posted = report(submit)
    assert posted.startswith("### \N{CROSS MARK} Error caused in a modal\n")
    assert "Error in modal-\n<PageJumpModal " in posted
    assert "what the user typed" not in posted
