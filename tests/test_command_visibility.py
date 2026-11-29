"""Discord offers the commands only to members who might use them."""

from unittest.mock import MagicMock

import discord
import pytest
from discord.ext import commands

from cogs.commands.modmail import ModMailCommands
from cogs.commands.owner import OwnerCommands


@pytest.mark.parametrize(
    ("cog", "name", "needed"),
    [
        (
            ModMailCommands,
            "modmail",
            discord.Permissions(manage_messages=True),
        ),
        (OwnerCommands, "owner", discord.Permissions(administrator=True)),
    ],
)
def test_every_command_of_a_cog_asks_discord_to_hide_it(
    cog: type[commands.Cog], name: str, needed: discord.Permissions
) -> None:
    listed = cog(MagicMock()).get_app_commands()

    assert [command.name for command in listed] == [name]
    (group,) = listed
    assert isinstance(group, discord.app_commands.Group)
    tree = discord.app_commands.CommandTree(
        discord.Client(intents=discord.Intents.none())
    )
    assert group.to_dict(tree)["default_member_permissions"] == needed.value
