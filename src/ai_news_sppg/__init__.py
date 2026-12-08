"""AI-News-SPPG package."""

__version__ = "0.1.0"


def status_message(message: str | None = None) -> str:
    """Return a short CLI status message."""
    return message or "AI-News-SPPG is ready."
