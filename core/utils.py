import logging
import os
from datetime import datetime
from logging.handlers import RotatingFileHandler

from core.config import (
    LOG_DEBUG,
    LOG_DIR,
    LOG_FILE,
    LOG_LEVEL,
    MAX_LOG_SIZE,
    MAX_LOGS,
)


def setup_logging() -> None:
    """
    Configure logging for the application.

    This function ensures the log directory exists, rotates old log files, removes excess logs,
    and sets up a rotating file handler for the root logger. It also suppresses logging for
    noisy third-party libraries.
    """
    os.makedirs(LOG_DIR, exist_ok=True)

    if os.path.exists(LOG_FILE):
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        rotated_name = os.path.join(LOG_DIR, f"{timestamp}.log")
        os.rename(LOG_FILE, rotated_name)

    log_files = sorted(
        [f for f in os.listdir(LOG_DIR) if f.endswith(".log")],
        key=lambda x: os.path.getmtime(os.path.join(LOG_DIR, x)),
    )
    while len(log_files) > MAX_LOGS:
        os.remove(os.path.join(LOG_DIR, log_files.pop(0)))

    root_logger = logging.getLogger()
    root_logger.setLevel(
        logging.DEBUG
        if LOG_DEBUG
        else getattr(logging, LOG_LEVEL.upper(), logging.INFO)
    )

    formatter = logging.Formatter(
        fmt="[%(asctime)s] [%(levelname)s] [%(name)s:%(lineno)d] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=MAX_LOG_SIZE, backupCount=MAX_LOGS
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(root_logger.level)
    root_logger.addHandler(file_handler)

    for noisy_logger in [
        "httpx",
        "googleapiclient.discovery_cache",
        "werkzeug",
        "uvicorn",
        "fastapi",
    ]:
        logging.getLogger(noisy_logger).setLevel(logging.ERROR)
