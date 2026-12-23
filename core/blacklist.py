"""The two blacklists: changing them, listing them and telling people."""

import contextlib
from typing import TYPE_CHECKING, NamedTuple, cast

import discord

from backend.base_db import BaseData
from core.config import (
    APPEAL_URL,
    BLACKLIST_LOG_CHANNEL,
    OWNER_IDS,
    BotData,
)
from core.functions.owner_cmds import forget_blacklist_answer
from core.ui.layouts import (
    FOOTER,
    REASON_LIMIT,
    TEXT_LIMIT,
    box,
    clip,
    escape,
    neutralize,
    notice,
    profile,
)
from core.ui.paginator import Paginator

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

_PER_PAGE = 10

_APPEAL = (
    "**Appeal**\nYou may appeal this decision by visiting our website and "
    f"clicking [this link]({APPEAL_URL})."
)
_MISTAKE = (
    "**More Information**\nIf you believe this is a mistake, please join our "
    f"[support server]({BotData.SUPPORT_SERVER})."
)


class Blacklist(NamedTuple):
    """
    What differs between the two blacklists.

    Attributes
    ----------
    find, add, remove, fetch : str
        The statements for its table.
    prefix : str
        What the titles of its changes start with.
    added : str
        What a user is told when put on it. "{bot}" is the bot's name.
    removed : str
        What a user is told when taken off it.
    advice : tuple of str
        What follows the reason when a user is put on it.
    list_title : str
        The title of the list.
    empty_title : str
        The title when nobody is on it.
    empty : str
        The text when nobody is on it.
    """

    find: str
    add: str
    remove: str
    fetch: str
    prefix: str
    added: str
    removed: str
    advice: tuple[str, ...]
    list_title: str
    empty_title: str
    empty: str


PERMANENT = Blacklist(
    find="SELECT user_id FROM perm_blacklist WHERE user_id = $1",
    add=(
        "INSERT INTO perm_blacklist (user_id, reason) VALUES ($1, $2) "
        "ON CONFLICT DO NOTHING"
    ),
    remove="DELETE FROM perm_blacklist WHERE user_id = $1",
    fetch="SELECT user_id, reason FROM perm_blacklist",
    prefix="Permanently ",
    added="You have been blacklisted from using {bot}.",
    removed="You have been unblacklisted from using {bot}!",
    advice=(
        f"{_APPEAL} Please provide a detailed explanation of your situation.",
        _MISTAKE,
        (
            "**Decision**\nWe ensure all blacklists are carefully considered "
            "and planned. While mistakes can occur, it is likely that this is "
            "not a mistake and you have violated our Terms of Service or "
            "Privacy Policy, or engaged in inappropriate behavior."
        ),
    ),
    list_title="Perm Blacklisted Users",
    empty_title="No Perm Blacklisted Users",
    empty="There are no perm blacklisted users.",
)

MISC = Blacklist(
    find="SELECT user_id FROM misc_blacklist WHERE user_id = $1",
    add=(
        "INSERT INTO misc_blacklist (user_id, reason) VALUES ($1, $2) "
        "ON CONFLICT DO NOTHING"
    ),
    remove="DELETE FROM misc_blacklist WHERE user_id = $1",
    fetch="SELECT user_id, reason FROM misc_blacklist",
    prefix="Misc ",
    added="You have been blacklisted from suggestions/bug reports.",
    removed=(
        "You have been unblacklisted and can now send suggestions/bug reports."
    ),
    advice=(_APPEAL, _MISTAKE),
    list_title="Misc Blacklisted Users",
    empty_title="No Blacklisted Users",
    empty="There are no misc blacklisted users.",
)


def _reason(reason: object) -> str:
    return clip(neutralize(str(reason)), REASON_LIMIT)


async def _answer(
    interaction: discord.Interaction, title: str, text: str
) -> None:
    await interaction.followup.send(
        view=notice(title, text, error=True), ephemeral=True
    )


async def change(
    interaction: discord.Interaction,
    blacklist: Blacklist,
    action: str,
    member: discord.User | discord.Member,
    reason: str,
) -> None:
    """
    Put a user on a blacklist or take them off, and tell who needs to know.

    The caller checks who may do this. The answer is for them alone.

    Parameters
    ----------
    interaction : discord.Interaction
        The command, not answered yet.
    blacklist : Blacklist
        Which list.
    action : str
        "blacklist" or "unblacklist".
    member : discord.User or discord.Member
        Who it is about.
    reason : str
        Why.
    """
    await interaction.response.defer(ephemeral=True)
    client = interaction.client
    user_id = int(member.id)
    name = escape(member.name)
    action = action.lower()
    if action not in {"blacklist", "unblacklist"}:
        await _answer(
            interaction,
            "Invalid Action",
            "The action must be either `blacklist` or `unblacklist`.",
        )
        return
    adding = action == "blacklist"
    if adding and user_id in OWNER_IDS:
        await _answer(interaction, "Error", "Owners cannot be blacklisted.")
        return
    listed = cast(
        "object",
        await BaseData.db_connection.fetchrow(blacklist.find, user_id),
    )
    if bool(listed) is adding:
        state = "is already" if adding else "is not"
        await _answer(interaction, "Error", f"**{name}** {state} blacklisted.")
        return
    if adding:
        await BaseData.db_connection.execute(blacklist.add, user_id, reason)
    else:
        await BaseData.db_connection.execute(blacklist.remove, user_id)
    forget_blacklist_answer(user_id)

    title = f"{blacklist.prefix}{'Blacklisted' if adding else 'Unblacklisted'}"
    why = f"**Reason**\n{_reason(reason)}"
    bot_name = escape(client.user.name) if client.user else "this bot"
    told = (blacklist.added if adding else blacklist.removed).format(
        bot=bot_name
    )
    advice = blacklist.advice if adding else ()
    with contextlib.suppress(discord.Forbidden):
        await member.send(
            view=notice(
                title,
                "\n\n".join([told, why, *advice]),
                error=adding,
                success=not adding,
            )
        )

    channel = client.get_channel(BLACKLIST_LOG_CHANNEL)
    done = f"has been **{action}ed**."
    if isinstance(channel, discord.TextChannel):
        text = (
            f"**{escape(str(interaction.user))}**\n### {title}\n"
            f"**{name}** ({user_id}) {done}\n\n{why}"
        )
        post = discord.ui.LayoutView()
        post.add_item(box(profile(text, interaction.user.display_avatar.url)))
        await channel.send(view=post)

    await interaction.followup.send(
        view=notice(title, f"**{name}** {done}", success=True), ephemeral=True
    )


def _pages(title: str, entries: list[str]) -> list[str]:
    """Put ten entries on a page, or fewer when they would not fit."""
    top = f"### {title}"
    room = TEXT_LIMIT - len(FOOTER)
    pages: list[list[str]] = []
    for entry in entries:
        if (
            not pages
            or len(pages[-1]) > _PER_PAGE
            or len("\n\n".join([*pages[-1], entry])) > room
        ):
            pages.append([top])
        pages[-1].append(entry)
    return ["\n\n".join(page) for page in pages]


async def show(interaction: discord.Interaction, blacklist: Blacklist) -> None:
    """
    Show who is on a blacklist, a page at a time.

    The caller checks who may see it. Nobody else is shown the list.

    Parameters
    ----------
    interaction : discord.Interaction
        The command, not answered yet.
    blacklist : Blacklist
        Which list.
    """
    await interaction.response.defer(ephemeral=True)
    rows = cast(
        "Sequence[Mapping[str, object]]",
        await BaseData.db_connection.fetch(blacklist.fetch),
    )
    if not rows:
        await _answer(interaction, blacklist.empty_title, blacklist.empty)
        return

    entries: list[str] = []
    for row in rows:
        user_id = cast("int", row["user_id"])
        name = "Unknown"
        # Whatever goes wrong with one lookup, the list is still shown.
        with contextlib.suppress(Exception):
            name = (await interaction.client.fetch_user(user_id)).name
        lines = (
            f"**{escape(name)}**",
            f"**ID**: {user_id}",
            f"**Reason**: {_reason(row['reason'])}",
        )
        entries.append("\n".join(lines))
    await Paginator(interaction, _pages(blacklist.list_title, entries)).start()
