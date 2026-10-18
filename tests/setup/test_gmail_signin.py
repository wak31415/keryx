"""Tests for the one Google sign-in behind `keryx auth login google`: a consent link for
Gmail and Calendar, then the redirect address exchanged once for the token workspace-mcp
and `check_email` both read."""

import base64
import json
import stat
from urllib.parse import parse_qs, urlparse

import pytest

from keryx.integrations.gmail import TOKEN_URL, token_path
from keryx.setup.google import (
    PENDING_FILE,
    REDIRECT_URI,
    SCOPES,
    GoogleSetupError,
    finish_signin,
    start_signin,
)


@pytest.fixture
def client(settings):
    settings.google_oauth_client_id = "cid"
    settings.google_oauth_client_secret = "csecret"
    return settings


class Response:
    def __init__(self, status, body):
        self.status_code, self.body = status, body

    def json(self):
        if self.body is None:
            raise ValueError("no json")
        return self.body


def id_token(claims: dict) -> str:
    """An ID token as Google's token endpoint hands one back; its signature is not read."""
    def part(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"{part({'alg': 'RS256'})}.{part(claims)}.signature"


GRANTED = {"refresh_token": "rt", "access_token": "at",
           "id_token": id_token({"email": "Sam+Keryx@example.com"})}


class FakePost:
    def __init__(self, status=200, body=GRANTED):
        self.response = Response(status, body)
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, data, timeout):
        self.calls.append((url, data))
        return self.response


def redirect(url: str, **overrides) -> str:
    state = parse_qs(urlparse(url).query)["state"][0]
    params = {"state": state, "code": "4/abc", "scope": "+".join(SCOPES), **overrides}
    return REDIRECT_URI + "/?" + "&".join(f"{k}={v}" for k, v in params.items() if v is not None)


def test_the_link_asks_for_gmail_and_calendar_with_pkce(client):
    url = start_signin(client)

    query = parse_qs(urlparse(url).query)
    assert query["client_id"] == ["cid"]
    assert query["scope"][0].split() == list(SCOPES)
    assert query["redirect_uri"] == [REDIRECT_URI]
    assert query["code_challenge_method"] == ["S256"]
    assert query["access_type"] == ["offline"]
    pending = client.data_dir / PENDING_FILE
    assert stat.S_IMODE(pending.stat().st_mode) == 0o600
    assert "csecret" not in url


def test_finishing_writes_one_token_where_and_as_workspace_mcp_keeps_it(client):
    url = start_signin(client)
    post = FakePost()

    path, address = finish_signin(client, redirect(url), post=post)

    [(posted_to, data)] = post.calls
    assert posted_to == TOKEN_URL
    assert (data["code"], data["grant_type"]) == ("4/abc", "authorization_code")
    assert data["code_verifier"] and data["redirect_uri"] == REDIRECT_URI
    assert address == "Sam+Keryx@example.com"
    # Its credential store's own name: `quote(email, safe="@._-")`.
    assert path == client.data_dir / "google" / "Sam%2BKeryx@example.com.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert json.loads(path.read_text()) == {
        "token": None,
        "refresh_token": "rt",
        "token_uri": TOKEN_URL,
        "client_id": "cid",
        "client_secret": "csecret",
        "scopes": list(SCOPES),
        "expiry": None,
    }
    assert not list(path.parent.glob(".*"))  # written atomically: no temporary left behind
    assert not (client.data_dir / PENDING_FILE).exists()  # the verifier is used up
    client.user_google_email = address
    assert token_path(client) == path


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"state": "someone-else"}, "different sign-in"),
        ({"code": None}, "no code"),
        ({"error": "access_denied"}, "access_denied"),
        ({"scope": "openid+https://www.googleapis.com/auth/gmail.readonly"}, "not all granted"),
    ],
)
def test_a_redirect_that_does_not_fit_is_refused(client, change, says):
    url = start_signin(client)

    with pytest.raises(GoogleSetupError, match=says):
        finish_signin(client, redirect(url, **change), post=FakePost())


@pytest.mark.parametrize(
    "post", [FakePost(400, {"error": "invalid_grant"}), FakePost(200, {}), FakePost(502, None)]
)
def test_google_refusing_the_code_is_said(client, post):
    url = start_signin(client)

    with pytest.raises(GoogleSetupError, match="refused the code"):
        finish_signin(client, redirect(url), post=post)
    assert not (client.data_dir / "google").exists()


@pytest.mark.parametrize("token", [None, "not-a-jwt", id_token({"sub": "1"})])
def test_a_token_that_names_no_account_is_refused_and_nothing_is_written(client, token):
    url = start_signin(client)
    body = {"refresh_token": "rt", **({"id_token": token} if token else {})}

    with pytest.raises(GoogleSetupError, match="did not say which account"):
        finish_signin(client, redirect(url), post=FakePost(body=body))
    assert not (client.data_dir / "google").exists()


def test_finishing_with_nothing_started_says_to_start(client):
    with pytest.raises(GoogleSetupError, match="run `keryx auth login google` first"):
        finish_signin(client, REDIRECT_URI + "/?code=x&state=y", post=FakePost())


def test_no_oauth_client_says_where_one_goes(settings):
    with pytest.raises(GoogleSetupError, match="no Google OAuth client"):
        start_signin(settings)
