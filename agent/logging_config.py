"""
Agent Logging Configuration.

Rotating file handler for CyberMonitor agent logs.
Log directory: C:\\ProgramData\\CyberMonitor\\logs\\  (Windows)
               ~/.cybermonitor/logs/                (dev/Linux fallback)

Log level is configurable via policy push.
"""

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def _get_log_dir() -> Path:
    """Determine the log directory based on platform."""
    if sys.platform == "win32":
        base = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        return base / "CyberMonitor" / "logs"
    # Dev / Linux fallback
    return Path.home() / ".cybermonitor" / "logs"


DEFAULT_LOG_DIR = _get_log_dir()
DEFAULT_MAX_BYTES = 10 * 1024 * 1024  # 10 MB per file
DEFAULT_BACKUP_COUNT = 5  # Keep 5 rotated files (50 MB total max)
DEFAULT_LOG_LEVEL = "INFO"

_configured = False


def configure_logging(
    log_dir: Path | None = None,
    log_level: str = DEFAULT_LOG_LEVEL,
    max_bytes: int = DEFAULT_MAX_BYTES,
    backup_count: int = DEFAULT_BACKUP_COUNT,
    component: str = "agent",
) -> logging.Logger:
    """Configure rotating file logging for the agent.

    Args:
        log_dir: Directory for log files (created if missing).
        log_level: Logging level string (DEBUG, INFO, WARNING, ERROR).
        max_bytes: Max size per log file before rotation.
        backup_count: Number of backup files to keep.
        component: Component name for the log file (e.g. 'service', 'helper').

    Returns:
        The configured root logger.
    """
    global _configured

    if log_dir is None:
        log_dir = DEFAULT_LOG_DIR

    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"cm-{component}.log"

    # Numeric level
    numeric_level = getattr(logging, log_level.upper(), logging.INFO)

    # Create formatter
    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)-7s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Rotating file handler
    file_handler = RotatingFileHandler(
        filename=str(log_file),
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(numeric_level)
    file_handler.setFormatter(formatter)

    # Console handler (always INFO+)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)

    # Configure root logger
    root = logging.getLogger()
    root.setLevel(numeric_level)

    # Avoid duplicate handlers on reconfigure
    if not _configured:
        root.addHandler(file_handler)
        root.addHandler(console_handler)
        _configured = True
    else:
        # Update existing handlers
        for h in root.handlers:
            if isinstance(h, RotatingFileHandler):
                h.setLevel(numeric_level)
            h.setFormatter(formatter)

    # Also configure the component-specific logger
    logger = logging.getLogger(f"cybermonitor.{component}")
    logger.setLevel(numeric_level)

    logger.info(
        "Logging configured: file=%s level=%s max=%dMB backups=%d",
        log_file,
        log_level,
        max_bytes // (1024 * 1024),
        backup_count,
    )

    return logger


def update_log_level(level: str) -> None:
    """Dynamically update the log level (e.g. from a policy push)."""
    numeric = getattr(logging, level.upper(), None)
    if numeric is None:
        print(f"[logging] Invalid log level: {level}")
        return

    root = logging.getLogger()
    root.setLevel(numeric)
    for h in root.handlers:
        if isinstance(h, RotatingFileHandler):
            h.setLevel(numeric)
    print(f"[logging] Level updated to {level.upper()}")
