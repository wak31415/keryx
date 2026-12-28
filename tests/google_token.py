"""A Google sign-in on disk, as `keryx auth login google` leaves one, for tests that only
need there to be one."""

from pathlib import Path

from keryx.config import Settings
from keryx.integrations import google


def signed_in(settings: Settings, address: str = "sam@example.com",
              services: tuple[str, ...] = tuple(google.SERVICES)) -> Path:
    return google.write_token(settings, google.GoogleToken(
        refresh_token="rt", client_id="cid", client_secret="csecret",
        scopes=google.requested_scopes(services), email=address))
