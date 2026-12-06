"""Check who may act on a ticket, and close it."""

import asyncio
import logging
from datetime import UTC, datetime

import discord

from backend.tickets_db import MessageData, save_closed_ticket
from core.config import MODMAIL_DASHBOARD_URL
from core.functions.owner_cmds import is_blacklisted
from core.tickets import (
    can_handle_tickets,
    closing,
    delivery_lock,
    is_closing,
    is_ticket_channel,
    ticket_user_id,
)
from core.transcript import attachment_links, transcript_text
from core.ui.layouts import blacklist_notice, box, heading, notice
from core.ui.relay import read_relayed

_logger: logging.Logger = logging.getLogger(__name__)

# How long the closing notice stays up before the channel is deleted.
CLOSE_DELAY_SECONDS = 3


def _refusal(interaction: discord.Interaction, action: str) -> str | None:
    """Say why this interaction may not act on the ticket, if it may not."""
    channel = interaction.channel
    if not isinstance(channel, discord.TextChannel) or not is_ticket_channel(
        channel
    ):
        return "This command can only be used in ModMail ticket channels."
    if not isinstance(
        interaction.user, discord.Member
    ) or not can_handle_tickets(interaction.user):
        return f"Only ModMail staff can {action}."
    if ticket_user_id(channel) is None:
        return "Invalid user ID in channel topic."
    if is_closing(channel.id):
        return "This ticket is already closing."
    return None


async def allowed_ticket(
    interaction: discord.Interaction, action: str = "close tickets"
) -> discord.TextChannel | None:
    """
    Get the ticket this interaction may act on, or tell the caller why not.

    A refusal answers the interaction, and only the caller sees it.

    Parameters
    ----------
    interaction : discord.Interaction
        An unanswered command, button press or form.
    action : str, optional
        What staff are doing, for the refusal of anyone else.

    Returns
    -------
    discord.TextChannel or None
        The ticket channel, or None if the caller was refused.
    """
    if await is_blacklisted(interaction):
        await interaction.response.send_message(
            view=blacklist_notice(), ephemeral=True
        )
        return None
    reason = _refusal(interaction, action)
    channel = interaction.channel
    if reason is not None or not isinstance(channel, discord.TextChannel):
        await interaction.response.send_message(
            view=notice("Error", str(reason)), ephemeral=True
        )
        return None
    return channel


def undelivered_notice() -> discord.ui.LayoutView:
    """
    Tell a user that their message did not reach a closing ticket.

    Returns
    -------
    discord.ui.LayoutView
        The notice.
    """
    return notice(
        "Ticket Closing",
        (
            "Your ticket is being closed, so this message was not delivered. "
            "Send it again in a moment to open a new ticket."
        ),
        error=True,
    )


async def close_ticket(
    bot: discord.Client, interaction: discord.Interaction
) -> None:
    """
    Save the transcript of a ticket, tell the user and delete the channel.

    Somebody who may not close it is told why, and only they see that.

    Parameters
    ----------
    bot : discord.Client
        The bot.
    interaction : discord.Interaction
        An unanswered command or button press in the ticket channel.
    """
    # Refused before deferring, so that only the caller sees the reason
    channel = await allowed_ticket(interaction)
    if channel is None:
        return

    user_id = int(str(channel.topic))
    # Nothing may be awaited between the check above and this block
    with closing(channel.id):
        await interaction.response.defer(thinking=True)
        # Let a delivery that already started reach the channel
        async with delivery_lock(channel.id):
            await _save_and_delete(bot, interaction, channel, user_id)


async def _save_and_delete(
    bot: discord.Client,
    interaction: discord.Interaction,
    channel: discord.TextChannel,
    user_id: int,
) -> None:
    """Close a ticket whose close has been answered with a deferral."""
    user = bot.get_user(user_id)
    member = channel.guild.get_member(user_id)
    user_name = (
        member.name if member else (user.name if user else "Unknown User")
    )

    saved = await save_closed_ticket(
        channel_id=str(channel.id),
        channel_name=channel.name,
        user_id=str(user_id),
        user_name=user_name,
        closed_by=interaction.user.name,
        created_at=channel.created_at,
        closed_at=datetime.now(UTC),
        messages=await _transcript(bot, channel, user_id),
    )

    # The channel is the only copy until the save succeeds
    if not saved:
        await interaction.followup.send(
            view=notice(
                "Error",
                (
                    "The transcript could not be saved, so this ticket "
                    "was not closed. Please try again."
                ),
            )
        )
        return

    await interaction.followup.send(
        view=notice(
            "Closing ModMail Thread",
            "This channel will be deleted in 3 seconds.",
        )
    )
    # Only now: the first follow-up of a public deferral is always public
    if not user:
        await interaction.followup.send(
            view=notice(
                "Warning",
                (
                    "Could not find the user for this ticket. "
                    "Continuing with close..."
                ),
            ),
            ephemeral=True,
        )

    if user:
        try:
            await user.send(view=_closed_notice(channel.id))
        except Exception:
            _logger.exception("Failed to send DM to user %s", user_id)

    await asyncio.sleep(CLOSE_DELAY_SECONDS)

    try:
        await channel.delete()
    except Exception:
        _logger.exception("Failed to delete channel %s", channel.id)


def _closed_notice(channel_id: int) -> discord.ui.LayoutView:
    """Tell the user the ticket is closed and link the transcript."""
    link: discord.ui.Button[discord.ui.LayoutView] = discord.ui.Button(
        label="View Transcript",
        url=f"{MODMAIL_DASHBOARD_URL}/dashboard/tickets/{channel_id}",
    )
    text = heading(
        "ModMail Thread Closed",
        (
            "Your modmail thread has been closed. Here is the "
            "transcript of the conversation."
        ),
    )
    view = discord.ui.LayoutView()
    view.add_item(
        box(discord.ui.TextDisplay(text), discord.ui.ActionRow(link))
    )
    return view


async def _transcript(
    bot: discord.Client, channel: discord.TextChannel, user_id: int
) -> list[MessageData]:
    """Read what was written in a ticket, oldest first."""
    messages: list[MessageData] = []
    async for message in channel.history(limit=None, oldest_first=True):
        # Keep what people wrote, including replies; skip system notices
        if message.type not in (
            discord.MessageType.default,
            discord.MessageType.reply,
        ):
            continue
        # Other bots and webhooks said nothing the user was sent.
        if message.author.bot and (
            bot.user is None or message.author.id != bot.user.id
        ):
            continue

        author_id = str(message.author.id)
        author_member = channel.guild.get_member(message.author.id)
        author_name = (
            author_member.name if author_member else message.author.name
        )
        content = message.content
        links = attachment_links(message)

        # Staff are members who manage messages, and anyone who left the
        # server without being the user of the ticket
        is_staff = message.author.id != user_id and (
            author_member is None
            or author_member.guild_permissions.manage_messages
        )

        if bot.user and message.author.id == bot.user.id:
            relayed = read_relayed(message)
            if relayed is not None:
                # A card carries what the user of the ticket sent
                if relayed.author:
                    author_name = relayed.author
                    author_id = str(user_id)
                    is_staff = False
                content = relayed.text
                links = relayed.links
            elif message.embeds or message.components:
                continue  # a ticket header or a notice

        text = transcript_text(content, links)
        if text:
            messages.append(
                {
                    "author_id": author_id,
                    "author_name": author_name,
                    "content": text,
                    "is_staff": is_staff,
                    "created_at": message.created_at,
                }
            )
    return messages
