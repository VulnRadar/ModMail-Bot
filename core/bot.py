from typing import override

import discord
from discord.ext import commands

from core.config import OWNER_IDS, BotData
from core.mention_tree import CustomMentionTree
from core.views.modmail_views import CloseTicketView


class Bot(commands.AutoShardedBot):
    """
    Represents the main bot instance.

    This class extends `commands.AutoShardedBot` and provides custom behavior for the bot's setup process,
    including command synchronization and dynamic configuration updates.

    Attributes
    ----------
    tree : CustomMentionTree
        The custom command tree used for handling interactions.
    """

    def __init__(self, intents: discord.Intents) -> None:
        """
        Initialize the bot instance.

        Parameters
        ----------
        intents : discord.Intents
            The intents to be used by the bot for interacting with Discord.
        """
        # An empty owner list would let anyone pass the owner check.
        if not OWNER_IDS:
            raise ValueError(
                "OWNER_IDS in core/config.py must list at least one user ID."
            )

        super().__init__(
            command_prefix="/",
            intents=intents,
            help_command=None,
            tree_cls=CustomMentionTree,
            owner_ids=OWNER_IDS,
            chunk_guilds_at_startup=True,
            # The one ping the bot makes is allowed where it is sent.
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.tree: CustomMentionTree
        # What the process exits with once the bot is closed.
        self.exit_code: int = 0

    @override
    async def setup_hook(self) -> None:
        """
        Called when the bot logs in.

        This method handles the synchronization of commands and updates bot-related configurations,
        such as the avatar URL, which the owner notifications show.
        """
        # from core.config import SYNC_GUILD_ID
        #
        # synced_global = await self.tree.sync()
        # synced_guild = await self.tree.sync(
        #     guild=discord.Object(SYNC_GUILD_ID)
        # )
        #
        # global_cmds = len(synced_global)
        # guild_cmds = len(synced_guild)
        # print(f"Synced {global_cmds} global commands.")
        # print(f"Synced {guild_cmds} guild commands.")

        self.add_view(CloseTicketView())

        if self.user is not None:
            if self.user.avatar:
                BotData.AVATAR_URL = self.user.avatar.url
            else:
                BotData.AVATAR_URL = None

            print(
                f"\033[93m{self.user.name} has logged in successfully.\033[0m"
            )
