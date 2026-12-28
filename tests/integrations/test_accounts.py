"""The accounts Keryx connects to, as the Mac app's Integrations section shows them.

Each is connected or not, and when not, says why in the app's words — never a command,
because the app has a button for each — with nothing on the network but `gh`, faked here.
"""

import json

import pytest
from google_token import signed_in

from keryx import plugins
from keryx.integrations import accounts
from keryx.issues import SKILL, GhStatus
from keryx.setup import google as google_setup

IDS = ["google", "slack", "github", "openai-admin", "anthropic-admin"]
KEYS = {"id", "title", "description", "connected", "why", "secrets", "settings", "signin",
        "accounts", "used_by", "client_saved"}
#: The cards that sign in with Google's OAuth client, and so say whether it is saved.
GOOGLE = ("google",)


def gh_never():
    raise AssertionError("gh was asked while issue reports are off")


def rows(settings, gh=gh_never, **kwargs):
    return {row["id"]: row for row in accounts.integrations(settings, gh_status=gh, **kwargs)}


@pytest.fixture
def checkout(tmp_path):
    """A Keryx clone with the report skill in it."""
    root = tmp_path / "checkout"
    (root / SKILL).parent.mkdir(parents=True)
    (root / SKILL).write_text("# skill\n")
    return root


def with_client(settings):
    return settings.model_copy(update={"google_oauth_client_id": "id.apps",
                                       "google_oauth_client_secret": "client-shh"})


def test_a_fresh_machine_has_all_five_and_none_is_connected(settings):
    found = accounts.integrations(settings, gh_status=gh_never)

    assert [row["id"] for row in found] == IDS
    for row in found:
        assert set(row) == KEYS
        assert row["connected"] is False
        assert row["why"], row["id"]
        # The app has a button for each: a command in a card is one it cannot run.
        assert "`" not in row["why"] and "keryx " not in row["why"], row["why"]
        assert all(secret["set"] is False for secret in row["secrets"])


def test_each_says_what_it_edits_how_it_signs_in_and_which_plugins_use_it(settings):
    found = rows(settings)

    assert {name: row["used_by"] for name, row in found.items()} == {
        "google": ["check_email", "check_calendar", "add_calendar_event", "find_document"],
        "slack": ["slack_report", "slack_read", "slack_message"], "github": [],
        "openai-admin": ["check_billing"], "anthropic-admin": ["check_billing"],
    }
    assert {name: row["signin"] for name, row in found.items()} == {
        "google": "google", "slack": "slack", "github": "gh",
        "openai-admin": None, "anthropic-admin": None,
    }
    assert found["google"]["title"] == "Google"
    assert found["slack"]["secrets"] == []  # its tokens go in with the sign-in
    assert found["openai-admin"]["secrets"] == [
        {"key": "OPENAI_ADMIN_KEY", "title": "OpenAI admin key", "set": False}
    ]
    assert [s["key"] for s in found["anthropic-admin"]["secrets"]] == ["ANTHROPIC_ADMIN_KEY"]
    assert found["github"]["settings"] == ["ISSUE_REPORTING", "ISSUE_REPO"]
    assert "GOOGLE_WORKSPACE_MCP" in found["google"]["settings"]
    # The OAuth client is configuration: Disconnect leaves it.
    assert "GOOGLE_CLIENT_SECRETS_FILE" not in found["google"]["settings"]


def test_a_secret_set_connects_its_card_and_its_value_is_never_shown(settings):
    settings = settings.model_copy(update={"slack_bot_token": "xoxb-shh",
                                           "anthropic_admin_key": "sk-ant-admin-shh"})

    found = rows(settings)

    assert found["slack"]["connected"] is True
    assert found["anthropic-admin"]["connected"] is True
    assert found["anthropic-admin"]["secrets"][0]["set"] is True
    assert found["openai-admin"]["connected"] is False
    assert "shh" not in json.dumps(list(found.values()))


def test_the_google_cards_say_whether_the_shared_client_is_saved(settings):
    before, after = rows(settings), rows(with_client(settings))

    for name in IDS:
        if name in GOOGLE:
            assert before[name]["client_saved"] is False
            assert after[name]["client_saved"] is True
        else:  # no OAuth client of theirs to save
            assert before[name]["client_saved"] is None
            assert after[name]["client_saved"] is None


def test_google_says_who_is_signed_in_and_what_was_granted(settings):
    assert rows(settings)["google"]["why"] == "Not signed in."
    assert rows(settings)["google"]["accounts"] == []

    signed_in(settings, "ada@example.com", ("gmail", "calendar"))
    found = rows(settings)["google"]

    assert found["connected"] is True and found["why"] is None
    [account] = found["accounts"]
    assert account["name"] == account["title"] == "ada@example.com"
    assert {each["id"]: each["granted"] for each in account["grants"]} == {
        "gmail": True, "calendar": True, "drive": False, "docs": False, "sheets": False,
        "slides": False}


def test_a_google_sign_in_that_granted_nothing_is_not_connected(settings):
    signed_in(settings, services=())

    found = rows(settings)["google"]

    assert found["connected"] is False and "nothing was allowed" in found["why"]


def test_a_google_client_given_and_not_yet_signed_in_with_counts_as_saved(settings):
    google_setup.stage_client(settings, json.dumps(
        {"installed": {"client_id": "id.apps", "client_secret": "client-shh"}}))

    assert rows(settings)["google"]["client_saved"] is True


def slack_on_file(settings, **tables):
    plugins.write_config(settings, "slack_report", {
        "channel_id": "U0OWNER", "owner_id": "U0OWNER", "allow": ["requests"], "team": "Acme",
        "team_id": "T0ACME", "bot_user_id": "U0KERYX", **tables})


def test_slack_says_each_workspace_and_what_is_ticked_there(settings):
    slack_on_file(settings, workspaces={"work": {"allow": [], "channel_id": "U0WORK",
                                                 "owner_id": "U0WORK"}})
    settings = settings.model_copy(update={
        "slack_bot_token": "xoxb-shh", "slack_app_token": "xapp-shh",
        "slack_workspace_tokens": {"work": {"bot": "xoxb-shh2"}}})

    found = rows(settings)["slack"]

    assert found["connected"] is True and found["why"] is None
    assert [(each["name"], each["title"]) for each in found["accounts"]] == [
        ("default", "Acme"), ("work", "work")]
    assert [[grant["id"] for grant in each["grants"] if grant["granted"]]
            for each in found["accounts"]] == [["requests"], []]
    assert "shh" not in json.dumps(found)


def test_slack_without_a_token_a_tick_needs_says_which(settings):
    slack_on_file(settings)

    found = rows(settings.model_copy(update={"slack_bot_token": "xoxb-1"}))["slack"]

    assert found["connected"] is True
    assert found["why"] == "Acme still needs its app token. Sign in again."


def test_a_slack_settings_file_that_does_not_load_is_said(settings):
    path = plugins.config_path(settings, "slack_report")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("allow = 3\n")

    found = rows(settings.model_copy(update={"slack_bot_token": "xoxb-1"}))["slack"]

    assert (found["connected"], found["accounts"]) == (False, [])
    assert "does not load" in found["why"]


def test_the_old_gmail_sign_in_alone_asks_for_the_new_one(settings):
    legacy = with_client(settings).data_dir / "gmail_token.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("{}")

    found = rows(with_client(settings))["google"]

    assert found["connected"] is False and "Sign in again" in found["why"]


def test_issue_reports_off_never_asks_gh(settings, checkout):
    found = rows(settings.model_copy(update={"keryx_checkout": checkout}))["github"]

    assert found["connected"] is False and found["why"] == "Issue reports are off."


@pytest.mark.parametrize(
    ("gh", "connected", "why"),
    [(GhStatus(installed=True, signed_in=True, account="ada"), True, None),
     (GhStatus(installed=False), False, "gh"),
     (GhStatus(installed=True, signed_in=False), False, "signed in")],
)
def test_issue_reports_on_are_as_ready_as_gh(settings, checkout, gh, connected, why):
    settings = settings.model_copy(update={"issue_reporting": True, "keryx_checkout": checkout})

    found = rows(settings, gh=lambda: gh)["github"]

    assert found["connected"] is connected
    assert (found["why"] is None) if why is None else (why in found["why"])


def test_issue_reports_on_without_the_skill_say_so_before_gh(settings, tmp_path):
    settings = settings.model_copy(update={"issue_reporting": True,
                                           "keryx_checkout": tmp_path / "nothing"})

    assert "checkout" in rows(settings)["github"]["why"]


def test_only_the_ids_asked_for_are_looked_at(settings):
    settings = settings.model_copy(update={"issue_reporting": True, "slack_bot_token": "x"})

    assert accounts.connected(settings, ["slack", "google"], gh_status=gh_never) == {
        "slack": True, "google": False,
    }


def test_an_unknown_id_is_refused(settings):
    with pytest.raises(KeyError):
        accounts.connected(settings, ["fax"])
