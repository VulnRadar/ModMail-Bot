import datetime
import time
from typing import TYPE_CHECKING

from discord import Object, app_commands
from discord.ext import commands

if TYPE_CHECKING:
    from core import Bot

start_time = time.time()
uptime = datetime.datetime.fromtimestamp(start_time)


async def count_commands(
    bot: "commands.Bot | Bot", guild_id: int
) -> tuple[int, int, int, int]:
    """
    Count the total number of commands and sub-commands for both global and guild-specific commands.

    Parameters
    ----------
    bot : commands.Bot or Bot
        The bot instance (either discord.py Bot or custom Bot).
    guild_id : int
        The guild ID to check for guild-specific commands.

    Returns
    -------
    tuple of int
        A tuple containing (total_commands, total_sub_commands, guild_commands, guild_sub_commands).
    """
    total_commands = 0
    total_sub_commands = 0
    guild_commands = 0
    guild_sub_commands = 0

    def count_sub_commands(group: app_commands.Group) -> int:
        """
        Recursively count sub-commands in a command group.

        Parameters
        ----------
        group : app_commands.Group
            The command group to count sub-commands for.

        Returns
        -------
        int
            The number of sub-commands in the group.
        """
        sub_command_count = 0
        for sub_command in group.commands:
            sub_command_count += 1
            if isinstance(sub_command, app_commands.Group):
                sub_command_count += count_sub_commands(sub_command)
        return sub_command_count

    # Count global commands
    for command in bot.tree.walk_commands():
        if command.parent is None:
            total_commands += 1
            if isinstance(command, app_commands.Group):
                total_sub_commands += count_sub_commands(command)

    # Count guild-specific commands
    guild = Object(id=guild_id)
    for command in bot.tree.walk_commands(guild=guild):
        if command.parent is None:
            guild_commands += 1
            if isinstance(command, app_commands.Group):
                guild_sub_commands += count_sub_commands(command)

    return (
        total_commands,
        total_sub_commands,
        guild_commands,
        guild_sub_commands,
    )
