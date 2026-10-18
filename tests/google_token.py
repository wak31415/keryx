"""A Google sign-in on disk, as `keryx auth login google` leaves one, for tests that only
need there to be one."""

from pathlib import Path

from keryx.config import Settings, write_private
from keryx.integrations.gmail import token_for


def signed_in(settings: Settings, address: str = "sam@example.com", text: str = "{}") -> Path:
    return write_private(token_for(settings, address), text)
