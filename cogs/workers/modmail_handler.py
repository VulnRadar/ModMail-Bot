"""Relay messages, edits and typing between users and ticket channels."""

import datetime
import logging

import discord
from discord.ext import commands

from core import Bot
from core.close import undelivered_notice
from core.cog import BaseCog
from core.config import MODMAIL_SERVER_ID
from core.cooldown import CoolDown
from core.emojis import GREEN_CHECK
from core.functions.owner_cmds import is_blacklisted_user
from core.tickets import (
    delivery_lock,
    find_ticket_channel,
    is_closing,
    ticket_user_id,
)
from core.ui.layouts import blacklist_notice, notice
from core.ui.relay import (
    PartialDeliveryError,
    mirror_edit,
    refused_notice,
    send_relayed,
)
from core.views.modmail_views import TicketOptionsView

_logger: logging.Logger = logging.getLogger(__name__)


class ModMailHandler(BaseCog, name="ModMail Handler"):
    """
    The listeners that make direct messages and ticket channels one talk.

    Parameters
    ----------
    bot : Bot
        The bot.
    """

    def __init__(self, bot: Bot) -> None:
        super().__init__(logger=_logger)
        self.bot: Bot = bot

    @commands.Cog.listener()
    async def on_typing(
        self,
        channel: discord.abc.Messageable,
        user: discord.User,
        _when: datetime.datetime,
    ) -> None:
        """
        Show on the other side of a ticket that somebody is typing.

        Parameters
        ----------
        channel : discord.abc.Messageable
            Where they type.
        user : discord.User
            Who types.
        _when : datetime.datetime
            When they started.
        """
        if user.bot:
            return

        if isinstance(channel, discord.DMChannel):
            guild = self.bot.get_guild(MODMAIL_SERVER_ID)
            if not guild:
                return
            modmail_channel = find_ticket_channel(guild, user.id)
            if modmail_channel and not await is_blacklisted_user(user.id):
                async with modmail_channel.typing():
                    pass

        elif isinstance(channel, discord.TextChannel):
            member = self._ticket_member(channel)
            if member and not await is_blacklisted_user(user.id):
                async with member.typing():
                    pass

    @commands.Cog.listener()
    async def on_message_edit(
        self, before: discord.Message, after: discord.Message
    ) -> None:
        """
        Apply an edit to the copy on the other side of the ticket.

        Parameters
        ----------
        before : discord.Message
            The message as it was.
        after : discord.Message
            The message as it is now.
        """
        if (
            before.author.bot
            or self.bot.user is None
            or await is_blacklisted_user(after.author.id)
        ):
            return

        ticket: discord.TextChannel | None = None
        destination: discord.abc.Messageable | None = None
        if isinstance(before.channel, discord.DMChannel):
            guild = self.bot.get_guild(MODMAIL_SERVER_ID)
            if guild is not None:
                ticket = find_ticket_channel(guild, before.author.id)
                destination = ticket
        elif isinstance(before.channel, discord.TextChannel):
            member = self._ticket_member(before.channel)
            if member:
                ticket = before.channel
                destination = await member.create_dm()

        if destination is None or ticket is None:
            return
        # What may not be sent now may not be changed either. A close reads
        # the history once it holds the lock, so check again inside it.
        async with delivery_lock(ticket.id):
            if not is_closing(ticket.id):
                await mirror_edit(destination, self.bot.user.id, before, after)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        """
        Relay a message to the other side of its ticket.

        Parameters
        ----------
        message : discord.Message
            Any message the bot can see.
        """
        if message.author.bot or message.author == self.bot.user:
            return

        if isinstance(message.channel, discord.DMChannel):
            await self._from_user(message)
        elif isinstance(message.channel, discord.TextChannel):
            await self._from_staff(message, message.channel)

    def _ticket_member(
        self, channel: discord.TextChannel
    ) -> discord.Member | None:
        user_id = ticket_user_id(channel)
        if user_id is None:
            return None
        return channel.guild.get_member(user_id)

    async def _from_user(self, message: discord.Message) -> None:
        """Handle a direct message: relay it, or offer to open a ticket."""
        if await is_blacklisted_user(message.author.id):
            await self._tell_blacklisted(message)
            return

        guild = self.bot.get_guild(MODMAIL_SERVER_ID)
        if guild is None:
            return
        channel = find_ticket_channel(guild, message.author.id)

        if not channel:
            await self._offer_ticket(message)
        elif is_closing(channel.id):
            # The channel is about to go, and this would go with it
            await message.channel.send(view=undelivered_notice())
        else:
            try:
                async with delivery_lock(channel.id):
                    await send_relayed(channel, message)
            except (discord.HTTPException, PartialDeliveryError) as error:
                _logger.exception(
                    "Discord refused a message from %s", message.author.id
                )
                await message.channel.send(view=refused_notice(error))
                return
            await message.add_reaction(GREEN_CHECK)

    async def _tell_blacklisted(self, message: discord.Message) -> None:
        # One notice in a while: otherwise every message draws one.
        allowed, _ = CoolDown.check(
            interaction=message,  # pyright: ignore[reportArgumentType]
            user=message.author,
            command="blacklisted",
        )
        if not allowed:
            return
        CoolDown.add(
            interaction=message,  # pyright: ignore[reportArgumentType]
            time_=120,
            user=message.author,
            command="blacklisted",
        )
        try:
            await message.author.send(view=blacklist_notice())
        except discord.Forbidden:
            _logger.info(
                "Could not tell %s about the blacklist", message.author.id
            )

    async def _offer_ticket(self, message: discord.Message) -> None:
        valid = CoolDown.check(
            interaction=message,  # pyright: ignore[reportArgumentType]
            user=message.author,
            command="modmail",
        )
        if not valid[0]:
            return

        CoolDown.add(
            interaction=message,  # pyright: ignore[reportArgumentType]
            time_=120,
            user=message.author,
            command="modmail",
        )

        view = TicketOptionsView(self.bot, message)
        view.message = await message.channel.send(view=view)
        await view.wait()

    async def _from_staff(
        self, message: discord.Message, channel: discord.TextChannel
    ) -> None:
        """Relay what is written in a ticket channel to its user."""
        user_id = ticket_user_id(channel)
        if user_id is None or await is_blacklisted_user(message.author.id):
            return
        if is_closing(channel.id):
            await channel.send(
                view=notice(
                    "Ticket Closing",
                    (
                        "This ticket is closing, so the message was not sent "
                        "to the user."
                    ),
                    error=True,
                )
            )
            return

        member = channel.guild.get_member(user_id)
        if not member:
            await channel.send(
                view=notice(
                    "User Not Found",
                    (
                        "The user associated with this thread could not be "
                        "found. They may have left the server."
                    ),
                    error=True,
                )
            )
            return

        try:
            await send_relayed(await member.create_dm(), message)
        except discord.Forbidden:
            await channel.send(
                view=notice(
                    "Message Not Delivered",
                    (
                        "This user's direct messages are closed to the bot, "
                        "so your message was not sent to them."
                    ),
                    error=True,
                )
            )
            return
        except PartialDeliveryError:
            _logger.exception(
                "Discord refused part of a message to %s", user_id
            )
            await channel.send(
                view=notice(
                    "Message Not Delivered",
                    (
                        "Only part of your message reached the user. The "
                        "rest was not delivered."
                    ),
                    error=True,
                )
            )
            return
        except discord.HTTPException:
            _logger.exception("Discord refused a message to %s", user_id)
            await channel.send(
                view=notice(
                    "Message Not Delivered",
                    (
                        "Discord refused your message, so it was not sent to "
                        "the user."
                    ),
                    error=True,
                )
            )
            return
        await message.add_reaction(GREEN_CHECK)


async def setup(bot: Bot) -> None:
    """
    Add the cog to the bot.

    Parameters
    ----------
    bot : Bot
        The bot.
    """
    await bot.add_cog(ModMailHandler(bot))
