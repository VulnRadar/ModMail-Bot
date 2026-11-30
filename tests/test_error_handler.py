"""What users and the log channel are told when a command fails."""

import logging
from pathlib import Path
from unittest.mock import MagicMock

import discord
import pytest
from discord import app_commands

from core import Bot
from core.config import LOG_CHANNEL
from core.extensions.error_handler import ErrorHandler
from core.ui import reports
from tests.ui_helpers import PRESSER, interaction, report, shown

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "MTAx.not-a-real-token"  # noqa: S105 (not a real token)
PRIVATE = f"password=hunter2 {TOKEN} the user wrote: my address is here"
APOLOGY = (
    "An unexpected error has occurred.\n"
    "The developers have been notified of it."
)


def _command(*names: str) -> MagicMock:
    """Build a command inside the named groups, outermost first."""
    parent = None
    for name in names[:-1]:
        group = MagicMock(spec=app_commands.Group)
        group.name = name
        group.parent = parent
        parent = group
    command = MagicMock(spec=app_commands.Command)
    command.name = names[-1]
    command.parent = parent
    return command


def _raise(message: str) -> None:
    raise ValueError(message)


def _invoke_error(
    command: MagicMock, message: str = PRIVATE
) -> app_commands.CommandInvokeError:
    try:
        _raise(message)
    except ValueError as error:
        wrapped = app_commands.CommandInvokeError(command, error)
        try:
            raise wrapped from error
        except app_commands.CommandInvokeError as raised:
            return raised
    raise AssertionError


def _handler() -> ErrorHandler:
    return ErrorHandler(MagicMock())


def _only_reply(item: MagicMock) -> tuple[str, bool]:
    sends = [
        *item.response.send_message.await_args_list,
        *item.followup.send.await_args_list,
    ]
    assert len(sends) == 1
    return shown(sends[0]), sends[0].kwargs["ephemeral"]


async def test_it_takes_over_the_tree_while_loaded(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    client = Bot(intents=discord.Intents.all())
    original = client.tree.on_error

    await client.load_extension("core.extensions.error_handler")

    cog = client.get_cog("Error Handler")
    assert cog is not None
    assert client.tree.on_error == cog.on_error  # pyright: ignore[reportAttributeAccessIssue]
    assert "Error Handler has been loaded." in caplog.text

    await client.unload_extension("core.extensions.error_handler")

    assert client.tree.on_error == original
    assert "Error Handler has been unloaded." in caplog.text


@pytest.mark.parametrize("done", [False, True])
async def test_an_unexpected_error_is_reported_then_apologised_for(
    done: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    command = _command("owner", "control-panel")
    item = interaction(done=done)
    item.command = command

    await _handler().on_error(item, _invoke_error(command))

    text, ephemeral = _only_reply(item)
    assert text == f"### \N{CROSS MARK} Sorry...\n{APOLOGY}"
    assert ephemeral is True
    assert item.followup.send.await_count == int(done)
    assert report(item).startswith("### \N{CROSS MARK} /owner control-panel\n")
    item.client.get_channel.assert_called_once_with(LOG_CHANNEL)
    printed = capsys.readouterr().err
    assert "Ignoring exception in command" in printed
    assert "Traceback" in printed


async def test_a_response_sent_meanwhile_becomes_a_followup() -> None:
    item = interaction(done=True)
    item.response.is_done = lambda: False

    await _handler().on_error(item, _invoke_error(_command("x")))

    item.followup.send.assert_awaited_once()


async def test_the_report_says_who_what_and_where() -> None:
    command = _command("modmail", "close")
    item = interaction()
    item.command = command

    await _handler().on_error(item, _invoke_error(command))

    text = report(item).partition("\n")[2]
    assert text.startswith("```\nError caused by-\n")
    assert text.endswith("```")
    for part in (
        "Author Name: someone",
        f"Author ID: {PRESSER}",
        "<class 'discord.app_commands.errors.CommandInvokeError'>",
        "ValueError",
        "test_error_handler.py",
        "in _raise",
    ):
        assert part in text


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(_invoke_error(_command("x")), id="invoke"),
        pytest.param(app_commands.AppCommandError(PRIVATE), id="plain"),
    ],
)
async def test_the_report_never_repeats_what_the_error_said(
    error: app_commands.AppCommandError,
) -> None:
    item = interaction()

    await _handler().on_error(item, error)

    text = report(item)
    for private in (TOKEN, "hunter2", "my address", "password"):
        assert private not in text


async def test_the_report_names_no_folder_of_the_server() -> None:
    command = _command("modmail", "close")
    item = interaction()
    item.command = command

    await _handler().on_error(item, _invoke_error(command))

    text = report(item)
    for folder in (str(ROOT), ROOT.as_posix(), ROOT.parent.name, "<frame "):
        assert folder not in text
    assert "tests/test_error_handler.py:" in text


@pytest.mark.parametrize(
    ("filename", "shown"),
    [
        (
            "/home/c/.local/lib/python3.12/site-packages/discord/ui/view.py",
            "discord/ui/view.py",
        ),
        ("/usr/local/lib/python3.12/asyncio/tasks.py", "asyncio/tasks.py"),
    ],
)
def test_a_library_is_named_without_its_folder(
    filename: str, shown: str
) -> None:
    assert reports.place(filename) == shown


async def test_a_long_traceback_still_fits() -> None:
    def deeper(left: int) -> None:
        if left:
            deeper(left - 1)
        _raise("deep")

    command = _command("x" * 300)
    with pytest.raises(ValueError, match="deep") as raised:
        deeper(200)
    wrapped = app_commands.CommandInvokeError(command, raised.value)
    item = interaction()
    item.command = command
    item.user.__str__.return_value = "n" * 5000

    await _handler().on_error(item, wrapped)

    assert report(item).endswith("```")


@pytest.mark.parametrize(
    ("names", "title"),
    [
        (("ping",), "/ping"),
        (("owner", "control-panel"), "/owner control-panel"),
        # The groups are listed innermost first, as they always were.
        (("owner", "update", "check"), "/update owner check"),
        ((), "Command not found"),
    ],
)
async def test_the_report_is_titled_with_the_command(
    names: tuple[str, ...], title: str
) -> None:
    item = interaction()
    item.command = _command(*names) if names else None

    await _handler().on_error(item, app_commands.AppCommandError())

    assert report(item).startswith(f"### \N{CROSS MARK} {title}\n")


async def test_an_error_in_a_direct_message_is_answered() -> None:
    item = interaction()
    item.channel = MagicMock(spec=discord.DMChannel)

    await _handler().on_error(item, app_commands.AppCommandError())

    text, _ = _only_reply(item)
    assert text.endswith(APOLOGY)
    report(item)


@pytest.mark.parametrize(
    ("kind", "description"),
    [
        (
            app_commands.BotMissingPermissions,
            (
                "I don't have the required permissions for this command, I "
                "need ``kick_members, ban_members`` permission to proceed "
                "with this command."
            ),
        ),
        (
            app_commands.MissingPermissions,
            (
                "You don't have the required permissions for this command, "
                "you need ``kick_members, ban_members`` permission to use "
                "this command."
            ),
        ),
    ],
)
async def test_missing_permissions_are_named_in_private(
    kind: type[app_commands.MissingPermissions], description: str
) -> None:
    item = interaction()

    await _handler().on_error(item, kind(["kick_members", "ban_members"]))

    text, ephemeral = _only_reply(item)
    assert text == f"### \N{CROSS MARK} Error\n{description}"
    assert ephemeral is True
    item.client.get_channel.return_value.send.assert_not_awaited()


async def test_a_changed_signature_asks_for_a_sync() -> None:
    item = interaction()
    error = app_commands.CommandSignatureMismatch(_command("close"))

    await _handler().on_error(item, error)

    text, ephemeral = _only_reply(item)
    assert text == (
        "### \N{CROSS MARK} Error\n"
        "The signature of the command close seems to be different by the one "
        "provided by discord. To fix this issue please request the developers "
        "to sync the commands. If the issue still persists please contact "
        "the devs."
    )
    assert ephemeral is False
    item.client.get_channel.return_value.send.assert_not_awaited()
