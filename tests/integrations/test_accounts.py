"""The accounts Keryx connects to, as the Mac app's Integrations section shows them.

Each is connected or not, and when not, says why in the app's words — never a command,
because the app has a button for each — with nothing on the network but `gh`, faked here.
"""

import json

import pytest
from google_token import signed_in

from keryx.integrations import accounts
from keryx.issues import SKILL, GhStatus

IDS = ["google", "slack", "github", "openai-admin", "anthropic-admin"]
KEYS = {"id", "title", "description", "connected", "why", "secrets", "settings", "signin",
        "used_by", "client_saved"}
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
        "google": ["check_email"], "slack": ["send_to_slack"], "github": [],
        "openai-admin": ["check_billing"], "anthropic-admin": ["check_billing"],
    }
    assert {name: row["signin"] for name, row in found.items()} == {
        "google": "google", "slack": None, "github": "gh",
        "openai-admin": None, "anthropic-admin": None,
    }
    assert found["google"]["title"] == "Google"
    assert found["slack"]["secrets"] == [
        {"key": "SLACK_BOT_TOKEN", "title": "Slack bot token", "set": False}
    ]
    assert [s["key"] for s in found["openai-admin"]["secrets"]] == ["OPENAI_ADMIN_KEY"]
    assert [s["key"] for s in found["anthropic-admin"]["secrets"]] == ["ANTHROPIC_ADMIN_KEY"]
    assert found["github"]["settings"] == ["ISSUE_REPORTING", "ISSUE_REPO"]
    assert "GOOGLE_WORKSPACE_MCP" in found["google"]["settings"]
    # The OAuth client is configuration: Disconnect leaves it.
    assert "GOOGLE_CLIENT_SECRETS_FILE" not in found["google"]["settings"]


def test_a_secret_set_connects_its_card_and_its_value_is_never_shown(settings):
    settings = settings.model_copy(update={"slack_bot_token": "xoxb-shh",
                                           "anthropic_admin_key": "sk-ant-admin-shh"})

    found = rows(settings)

    assert found["slack"]["connected"] is True and found["slack"]["why"] is None
    assert found["slack"]["secrets"][0]["set"] is True
    assert found["anthropic-admin"]["connected"] is True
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


def test_google_is_connected_by_its_one_sign_in_whatever_the_server_setting(settings):
    """Signing in is the card; `GOOGLE_WORKSPACE_MCP` is a setting it edits, on or off."""
    assert "OAuth client" in rows(settings)["google"]["why"]
    assert rows(with_client(settings))["google"]["why"] == "Not signed in."
    on = with_client(settings).model_copy(update={"google_workspace_mcp": True})
    assert rows(on)["google"]["why"] == "Not signed in."

    signed_in(settings, "ada@example.com")
    for each in (settings, on):
        assert rows(each)["google"]["connected"] is True
        assert rows(each)["google"]["why"] is None


def test_the_old_gmail_sign_in_alone_asks_for_the_new_one(settings):
    legacy = with_client(settings).data_dir / "gmail_token.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("{}")

    found = rows(with_client(settings))["google"]

    assert found["connected"] is False and "Sign in again" in found["why"]


@pytest.mark.parametrize("codex_has_connectors", [False, True])
def test_doctor_names_the_agents_without_google_from_the_registry(
    settings, monkeypatch, codex_has_connectors
):
    """One list, read from the registry, so it cannot drift when an agent changes."""
    import dataclasses

    from keryx.agents.registry import BACKENDS, without_google
    from keryx.doctor import google_check

    monkeypatch.setitem(BACKENDS, "codex", dataclasses.replace(
        BACKENDS["codex"], google_connectors=codex_has_connectors))
    settings = settings.model_copy(update={"agents_enabled": ["claude", "codex"]})

    named = without_google(settings)

    assert named == ([] if codex_has_connectors else ["Codex"])
    assert ("Codex" in google_check(settings).detail) is (not codex_has_connectors)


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
