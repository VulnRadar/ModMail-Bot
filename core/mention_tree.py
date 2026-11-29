from typing import override

import discord
from discord import Interaction, app_commands

from core.functions.owner_cmds import is_blacklisted
from core.ui.layouts import blacklist_notice

__all__ = ("CustomMentionTree",)


class CustomMentionTree(app_commands.CommandTree[discord.Client]):
    @override
    async def interaction_check(self, interaction: Interaction, /) -> bool:
        """Override the interaction check to handle blacklisted users."""
        if await is_blacklisted(interaction):
            if not interaction.response.is_done():
                if (
                    interaction.type
                    != discord.InteractionType.application_command
                ):
                    return True
                await interaction.response.send_message(
                    view=blacklist_notice(), ephemeral=True
                )
            return False
        return True
