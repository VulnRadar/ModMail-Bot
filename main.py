import asyncio
import logging
import os
import sys

import discord
import pyfiglet
from dotenv import load_dotenv

from backend.base_db import BaseData
from backend.base_pg import create_base_pool
from core import Bot
from core.config import ALL_COGS, COG_DIR
from core.updater.ui import watch_startup
from core.utils import setup_logging

# Load environment variables from a `.env` file
load_dotenv()

# Set up logging for the application
setup_logging()

_logger: logging.Logger = logging.getLogger(__name__)

# Retrieve the Discord bot token from the environment variables
TOKEN = os.getenv("DEVELOPER_TOKEN")
DB_HOST = os.getenv("DB_HOST")
DB_NAME = os.getenv("DB_NAME")
DB_PORT = os.getenv("DB_PORT")
DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")

# Set up Discord intents for the bot
intents = discord.Intents.all()


async def load_cogs(bot: Bot) -> None:
    """
    Load all cogs from the specified cog directory.

    Parameters
    ----------
    bot : Bot
        The bot instance to which the cogs will be loaded.
    """
    for folder in os.listdir(COG_DIR):
        for cog in os.listdir(COG_DIR + "/" + folder):
            if cog.endswith(".py"):
                cog_path = COG_DIR + "." + folder + "." + cog[:-3]
                await bot.load_extension(cog_path)
                cog_name = list(bot.cogs.keys())[-1]
                ALL_COGS.append(cog_name)
                ALL_COGS.sort()


async def load_core_cogs(bot: Bot) -> None:
    """
    Load the error handler and the status rotation.

    They are not listed in `ALL_COGS`, so the control panel cannot unload
    them.

    Parameters
    ----------
    bot : Bot
        The bot instance to which the cogs will be loaded.
    """
    for name in ("error_handler", "status_handler"):
        _logger.info("Loading extension: %s", name.title())
        await bot.load_extension(f"core.extensions.{name}")


async def main() -> int:
    """
    The main entry point for the bot application.

    This function initializes the bot, configures settings, loads cogs,
    and starts the bot using the provided token.

    Returns
    -------
    int
        The exit code to end with once the bot is closed.

    Raises
    ------
    ValueError
        If the Discord bot token is not set in the environment variables.
    """
    bot = Bot(intents=intents)

    # Set up Discord's internal logging
    discord.utils.setup_logging()

    # Establish a connection pool to the database
    BaseData.db_connection = await create_base_pool(
        host=DB_HOST,
        database=DB_NAME,
        port=DB_PORT,
        user=DB_USER,
        password=DB_PASSWORD,
        # Unset or empty leaves the choice to asyncpg, which reads PGSSLMODE.
        ssl=os.getenv("DB_SSL") or None,
        max_inactive_connection_lifetime=0,
    )
    print(pyfiglet.figlet_format("ModMail"))
    _logger.info("Connected to main database")

    # Load database schemas from the `schemas/` directory
    async with BaseData.db_connection.acquire() as connection:  # pyright: ignore[reportUnknownVariableType]
        for schema in os.listdir("schemas/"):
            with open(f"schemas/{schema}") as sql:
                _logger.info(f"Executing Schema: {schema}")
                await connection.execute(sql.read())

    # Load cogs and extensions
    await load_cogs(bot=bot)
    await load_core_cogs(bot=bot)

    # After the database, schemas and cogs: report in once ready.
    watch_startup(bot)

    # Ensure TOKEN is not None
    if not TOKEN:
        raise ValueError(
            "Discord bot token is not set in the environment variables."
        )

    # Start the bot using the token
    await bot.start(TOKEN)
    return bot.exit_code


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        _logger.info("KeyboardInterrupt detected.")
    except Exception as e:
        _logger.exception(f"An error occurred: {e}")
        sys.exit(1)
