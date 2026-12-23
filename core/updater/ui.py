"""The Discord side of updating: commands, confirmation and notices."""

import contextlib
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import cast, override

import discord
from discord import ButtonStyle, Interaction

import launcher
from core.bot import Bot
from core.config import (
    LOG_CHANNEL,
    UPDATE_CHECK_ON_START,
    UPDATE_OWNER_IDS,
    UPDATE_SIGNERS,
    BotData,
)
from core.ui.layouts import (
    REASON_LIMIT,
    box,
    clip,
    heading,
    neutralize,
    notice,
    plain,
)
from core.ui.views import ActionButton, BaseLayout
from core.updater import UpdateError, flow

_logger: logging.Logger = logging.getLogger(__name__)

CONFIRM_SECONDS = 120
# Leaves room in the message to say that nothing was changed.
_ERROR_LIMIT = 3500
_NONCE = re.compile(r"[0-9a-f]{16,64}")
_SOURCE = "the uploaded source"
_NEEDS_LAUNCHER = (
    "Installing and rolling back need the launcher. In the panel, set App "
    "py file to launcher.py and restart (see docs/updating.md)."
)


def _home() -> Path | None:
    folder = os.getenv("MODMAIL_HOME")
    return Path(folder) if folder else None


def _launcher_version() -> int | None:
    value = os.getenv("MODMAIL_LAUNCHER", "")
    return int(value) if value.isdecimal() else None


def _token() -> str | None:
    return os.getenv("GITHUB_UPDATE_TOKEN")


async def _log(bot: Bot, title: str, text: str) -> bool:
    """Post to the log channel and say whether that worked."""
    channel = bot.get_channel(LOG_CHANNEL)
    if not isinstance(channel, discord.TextChannel):
        _logger.warning("LOG_CHANNEL not found. %s: %s", title, text)
        return False
    try:
        await channel.send(view=notice(title, text))
    except (discord.HTTPException, OSError):
        _logger.exception("Could not post to LOG_CHANNEL: %s", title)
        return False
    return True


async def _reply(
    interaction: Interaction, view: discord.ui.LayoutView
) -> None:
    await interaction.followup.send(view=view, ephemeral=True)


def _without_home(text: str) -> str:
    """Leave out the folder of the server, which Discord need not show."""
    home = _home()
    return text.replace(str(home), ".") if home else text


def _unchanged(reason: object) -> str:
    shown = clip(neutralize(_without_home(str(reason))), _ERROR_LIMIT)
    return f"{shown}\nNothing was changed."


async def _begin(bot: Bot, interaction: Interaction, command: str) -> None:
    # Discord wants an answer within seconds, before any slower work.
    await interaction.response.defer(ephemeral=True, thinking=True)
    await _log(
        bot,
        "Update command",
        f"{interaction.user.mention} ran /owner update {command}.",
    )


async def _refuse(
    bot: Bot, interaction: Interaction, title: str, reason: object
) -> None:
    text = _unchanged(reason)
    await _log(bot, title, f"{interaction.user.mention}: {text}")
    await _reply(interaction, notice(title, text, error=True))


async def _allowed(bot: Bot, interaction: Interaction, command: str) -> bool:
    if interaction.user.id in UPDATE_OWNER_IDS:
        return True
    text = (
        f"Only the users in UPDATE_OWNER_IDS may {command}.\n"
        "Nothing was changed."
    )
    await interaction.response.send_message(
        view=notice("Not allowed", text, error=True), ephemeral=True
    )
    tried = f"{interaction.user.mention} tried /owner update {command}"
    await _log(bot, "Update refused", f"{tried} and is not allowed to.")
    return False


def _newest() -> str:
    return f"Version {BotData.VERSION} is running and it is the newest."


async def check(bot: Bot, interaction: Interaction) -> None:
    """
    Say whether a newer release exists. Works without the launcher.

    Parameters
    ----------
    bot : Bot
        The bot instance.
    interaction : Interaction
        The command.
    """
    await _begin(bot, interaction, "check")
    try:
        found = await flow.find_update(
            _token(), UPDATE_SIGNERS, BotData.VERSION
        )
    except UpdateError as error:
        await _refuse(bot, interaction, "Update check failed", error)
        return
    text = _newest()
    if found is not None:
        text = (
            f"Version {found.manifest.version} is available and its "
            f"signature is valid. Running {BotData.VERSION}. Use "
            "`/owner update install`."
        )
    await _reply(interaction, notice("Update check", text))


class ConfirmView(BaseLayout):
    """
    A question only the person who asked can answer, and only once.

    Parameters
    ----------
    bot : Bot
        The bot instance.
    requester : int
        The user who ran the command.
    label : str
        The text of the button that goes ahead.
    action : callable
        What that button does.
    question : str
        What is asked.
    """

    def __init__(
        self,
        bot: Bot,
        requester: int,
        label: str,
        action: Callable[[Interaction], Awaitable[None]],
        question: str,
    ) -> None:
        super().__init__(author=requester, timeout=CONFIRM_SECONDS)
        self._bot: Bot = bot
        self._requester: int = requester
        self._action: Callable[[Interaction], Awaitable[None]] = action
        self._answered: bool = False
        row: discord.ui.ActionRow[discord.ui.LayoutView] = (
            discord.ui.ActionRow(
                ActionButton(
                    self._confirm, label=label, style=ButtonStyle.green
                ),
                ActionButton(
                    self._cancel, label="Cancel", style=ButtonStyle.red
                ),
            )
        )
        text = heading("Please confirm", question)
        self.add_item(box(discord.ui.TextDisplay(text), row))

    @override
    async def interaction_check(self, interaction: Interaction) -> bool:
        """
        Allow the requester, if they may still change the version.

        Parameters
        ----------
        interaction : Interaction
            The button press.

        Returns
        -------
        bool
            Whether the press counts.
        """
        user = interaction.user.id
        if user == self._requester and user in UPDATE_OWNER_IDS:
            return True
        await interaction.response.send_message(
            view=plain("This button is not for you!", error=True),
            ephemeral=True,
        )
        return False

    async def _first_answer(self, interaction: Interaction) -> bool:
        if self._answered:
            await interaction.response.send_message(
                view=plain("This was already answered.", error=True),
                ephemeral=True,
            )
            return False
        self._answered = True
        self.stop()
        return True

    async def _confirm(self, interaction: Interaction) -> None:
        if await self._first_answer(interaction):
            await self._action(interaction)

    async def _cancel(self, interaction: Interaction) -> None:
        if not await self._first_answer(interaction):
            return
        await interaction.response.edit_message(
            view=notice("Cancelled", "Nothing was changed.")
        )
        await _log(
            self._bot,
            "Update cancelled",
            f"{interaction.user.mention} cancelled. Nothing was changed.",
        )


async def _ask(
    bot: Bot,
    interaction: Interaction,
    label: str,
    action: Callable[[Interaction], Awaitable[None]],
    question: str,
) -> None:
    view = ConfirmView(bot, interaction.user.id, label, action, question)
    view.message = await interaction.followup.send(
        view=view, ephemeral=True, wait=True
    )
    await _log(
        bot,
        "Update waiting for confirmation",
        f"{interaction.user.mention} was asked: {question}",
    )


async def _change(
    bot: Bot,
    interaction: Interaction,
    action: str,
    change: Callable[[], Awaitable[None]],
    done: str,
) -> None:
    """Make a confirmed change, then restart through the launcher."""
    await interaction.response.edit_message(
        view=notice(
            "Working", f"Starting the {action}. This can take some minutes."
        )
    )
    await _log(
        bot,
        "Update confirmed",
        f"{interaction.user.mention} confirmed the {action}.",
    )
    try:
        await change()
    except UpdateError as error:
        title = f"The {action} failed"
        text = _unchanged(error)
        await _log(bot, title, text)
        with contextlib.suppress(discord.HTTPException):
            await interaction.edit_original_response(
                view=notice(title, text, error=True)
            )
        return
    try:
        await _log(bot, "Restarting", done)
        # After a long install Discord may no longer accept the answer.
        with contextlib.suppress(discord.HTTPException):
            await interaction.edit_original_response(
                view=notice("Restarting", done, success=True)
            )
    finally:
        # The change is saved, so restart whatever happened above.
        bot.exit_code = launcher.RESTART_EXIT_CODE
        await bot.close()


async def install(bot: Bot, interaction: Interaction) -> None:
    """
    Offer to install the latest release.

    Parameters
    ----------
    bot : Bot
        The bot instance.
    interaction : Interaction
        The command.
    """
    if not await _allowed(bot, interaction, "install"):
        return
    await _begin(bot, interaction, "install")
    home, running_launcher = _home(), _launcher_version()
    if home is None or running_launcher is None:
        await _refuse(bot, interaction, "Cannot install", _NEEDS_LAUNCHER)
        return
    try:
        found = await flow.find_update(
            _token(), UPDATE_SIGNERS, BotData.VERSION
        )
    except UpdateError as error:
        await _refuse(bot, interaction, "Cannot install", error)
        return
    if found is None:
        await _reply(interaction, notice("Nothing to install", _newest()))
        return
    version = found.manifest.version
    done = f"Version {version} is installed. The bot restarts now to try it,"
    done += " and goes back by itself if that fails."

    async def confirmed(press: Interaction) -> None:
        await _change(
            bot,
            press,
            f"install of {version}",
            lambda: flow.install(home, found, _token(), running_launcher),
            done,
        )

    question = f"Install version {version} over {BotData.VERSION}?"
    await _ask(
        bot,
        interaction,
        "Install",
        confirmed,
        f"{question} The bot restarts when it is ready.",
    )


async def rollback(bot: Bot, interaction: Interaction) -> None:
    """
    Offer to go back to the previous version.

    Parameters
    ----------
    bot : Bot
        The bot instance.
    interaction : Interaction
        The command.
    """
    if not await _allowed(bot, interaction, "rollback"):
        return
    await _begin(bot, interaction, "rollback")
    home = _home()
    if home is None or _launcher_version() is None:
        await _refuse(bot, interaction, "Cannot roll back", _NEEDS_LAUNCHER)
        return
    try:
        state = flow.read_state(home)
    except UpdateError as error:
        await _refuse(bot, interaction, "Cannot roll back", error)
        return
    reason = None
    if state.trial is not None:
        reason = (
            f"Version {state.trial.version} is still on trial. Wait for it "
            "to be confirmed or rolled back."
        )
    elif not state.previous_set:
        reason = "There is no previous version to roll back to."
    if reason:
        await _refuse(bot, interaction, "Cannot roll back", reason)
        return
    current = state.current or _SOURCE
    previous = state.previous or _SOURCE

    async def confirmed(press: Interaction) -> None:
        await _change(
            bot,
            press,
            f"rollback to {previous}",
            lambda: flow.rollback(home),
            f"Rolled back to {previous}. The bot restarts now.",
        )

    question = f"Roll back from {current} to {previous}?"
    await _ask(
        bot,
        interaction,
        "Roll back",
        confirmed,
        f"{question} The database stays as it is.",
    )


async def status(bot: Bot, interaction: Interaction) -> None:
    """
    Show the running version and how updating is set up.

    Parameters
    ----------
    bot : Bot
        The bot instance.
    interaction : Interaction
        The command.
    """
    await _begin(bot, interaction, "status")
    running_launcher = _launcher_version()
    keys = len(UPDATE_SIGNERS)
    fields = {
        "Running": BotData.VERSION,
        "Launcher": f"version {running_launcher}"
        if running_launcher
        else "not used (set App py file to launcher.py)",
        "Signing keys": f"{keys} trusted"
        if keys
        else "No trusted key configured (UPDATE_SIGNERS)",
        "GitHub token": "set" if _token() else "not set",
        "Check on start": "on" if UPDATE_CHECK_ON_START else "off",
    }
    home = _home()
    if home is not None:
        try:
            state = flow.read_state(home)
        except UpdateError as error:
            fields["State"] = clip(neutralize(str(error)), REASON_LIMIT)
        else:
            fields["Current"] = state.current or _SOURCE
            fields["Previous"] = (
                state.previous or _SOURCE if state.previous_set else "none"
            )
            fields["On trial"] = (
                state.trial.version if state.trial else "nothing"
            )
    text = "\n".join(f"**{name}**\n{value}" for name, value in fields.items())
    await _reply(interaction, notice("Update status", text))


def _write_health(home: Path, nonce: str) -> None:
    folder = home / "updater" / "health"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / nonce).write_text("healthy\n", encoding="utf-8")


def _report_text(path: Path) -> str:
    data = cast(
        "dict[str, object]", json.loads(path.read_text(encoding="utf-8"))
    )
    text = _without_home(str(data["message"]))[:1000]
    errors = _without_home(str(data.get("stderr") or ""))
    if errors:
        # Kept inside one code block that fits in one message.
        tail = errors.replace("```", "'''")[-2700:]
        text = f"{text}\n```\n{tail}\n```"
    return text


async def _pass_on_report(bot: Bot, home: Path) -> None:
    path = home / "updater" / "report.json"
    if not path.is_file():
        return
    try:
        text = _report_text(path)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        _logger.warning("Dropping an unreadable update report.", exc_info=True)
    else:
        if not await _log(bot, "Update report", text):
            return
    path.unlink(missing_ok=True)


async def _notify_update(bot: Bot) -> None:
    try:
        found = await flow.find_update(
            _token(), UPDATE_SIGNERS, BotData.VERSION
        )
    except UpdateError as error:
        await _log(bot, "Update check failed", str(error))
        return
    if found is not None:
        text = f"Version {found.manifest.version} is available."
        await _log(
            bot, "Update available", f"{text} Use `/owner update install`."
        )


async def announce_startup(bot: Bot) -> None:
    """
    Report a healthy trial, pass on the launcher's report, check if asked.

    A trial counts as healthy once this message is in the log channel. By
    then the database, the schema files and every cog are ready.

    Parameters
    ----------
    bot : Bot
        The bot instance.
    """
    home = _home()
    if home is not None:
        nonce = os.getenv("MODMAIL_HEALTH_NONCE", "")
        text = f"Version {BotData.VERSION} started."
        text += " It is kept if it stays up a little longer."
        if _NONCE.fullmatch(nonce) and await _log(
            bot, "Update on trial", text
        ):
            _write_health(home, nonce)
        await _pass_on_report(bot, home)
    if UPDATE_CHECK_ON_START:
        await _notify_update(bot)


def watch_startup(bot: Bot) -> None:
    """
    Run :func:`announce_startup` the first time the bot is ready.

    Call this after every cog is loaded.

    Parameters
    ----------
    bot : Bot
        The bot instance.
    """

    async def on_ready() -> None:
        bot.remove_listener(on_ready, "on_ready")
        await announce_startup(bot)

    bot.add_listener(on_ready, "on_ready")
