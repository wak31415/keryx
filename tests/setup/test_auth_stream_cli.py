"""`keryx auth login NAME --json` on the command line: the stream the Mac app reads.

The sign-ins themselves are `tests/setup/test_auth_stream.py`'s; here, what the command adds
— the refusals as events, the stdin line, Cancel — with the child faked at its factory.
"""

import json

import pytest
from typer.testing import CliRunner

from keryx.cli import app
from keryx.config.store import ConfigStore
from keryx.setup import auth_stream, google, slack
from setup.auth_fakes import SIGN_IN, TOKEN, TOKEN_SHOWN, TYPED, URL, Clock, FakeChild
from setup.test_auth import PipedSlack, connected_slack
from setup.test_auth_stream import CLIENT_ID, SECRET
from setup.test_google import FakePost, ScriptedListener

runner = CliRunner()


def events(result) -> list[dict]:
    return [json.loads(line) for line in result.stdout.splitlines()]


@pytest.fixture
def child(monkeypatch, every_agent_installed):
    """The child `claude setup-token` would be, scripted, in place of a real terminal."""
    made = {}

    def spawn(script):
        def factory(argv, env):
            made["child"] = FakeChild(script, Clock())
            made["argv"] = argv
            return made["child"]

        monkeypatch.setattr(auth_stream, "PtyChild", factory)
        return made

    return spawn


def test_claude_streams_the_link_the_question_and_stores_the_token(child):
    made = child([*SIGN_IN, TYPED, *TOKEN_SHOWN])

    result = runner.invoke(app, ["auth", "login", "claude", "--json"], input="abc#def\n")

    assert result.exit_code == 0, result.output
    assert [event["event"] for event in events(result)] == ["open", "code", "done"]
    assert events(result)[0]["url"] == URL
    assert made["child"].typed == ["abc#def"]
    assert ConfigStore().stored()["CLAUDE_CODE_OAUTH_TOKEN"] == TOKEN
    assert TOKEN not in result.output


def test_cancel_is_the_one_ending_and_the_child_is_stopped(child):
    made = child([*SIGN_IN[:5], KeyboardInterrupt()])

    result = runner.invoke(app, ["auth", "login", "claude", "--json"])

    assert result.exit_code == 130
    assert events(result)[-1] == {"event": "cancelled"}
    assert made["child"].stopped


def test_the_service_is_refused_as_one_event(child, monkeypatch):
    monkeypatch.setenv("KERYX_ACTOR", "service")
    made = child([*SIGN_IN])

    result = runner.invoke(app, ["auth", "login", "claude", "--json"])

    assert result.exit_code == 1
    assert events(result) == [{"event": "error",
                               "message": "only the owner may sign in, at their own terminal",
                               "detail": None, "reason": None}]
    assert "child" not in made


@pytest.mark.parametrize(
    "argv",
    [["twitter"], ["gmail", "--callback-url", "http://localhost:1/?code=c"],
     ["claude", "--services", "gmail"], ["google", "--services", "fax"],
     ["google", "--stdin"], ["google", "--client-id", "x", "--client-file", "y"], ["slack"]],
    ids=["unknown", "two-step", "another's", "no-such-service", "slack's", "two-clients",
         "slack-with-nothing"],
)
def test_a_wrong_command_line_is_one_error_event_and_exit_2(argv):
    result = runner.invoke(app, ["auth", "login", *argv, "--json"])

    assert result.exit_code == 2
    assert [event["event"] for event in events(result)] == ["error"]


def test_an_unexpected_failure_is_still_one_ending(child, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(auth_stream, "stream", broken)

    result = runner.invoke(app, ["auth", "login", "codex", "--json"])

    assert result.exit_code == 1
    assert events(result) == [{"event": "error", "message": "Something unexpected stopped it.",
                               "detail": "RuntimeError: boom", "reason": None}]


def test_a_google_client_copied_by_hand_has_its_secret_on_stdin(monkeypatch):
    listener, post = ScriptedListener(), FakePost()
    monkeypatch.setattr(google, "listen", lambda: listener)
    monkeypatch.setattr(google.httpx, "post", post)

    result = runner.invoke(
        app, ["auth", "login", "google", "--json", "--client-id", CLIENT_ID], input=f"{SECRET}\n")

    assert result.exit_code == 0, result.output
    assert [event["event"] for event in events(result)] == ["open", "done"]
    assert post.calls[0][1]["client_secret"] == SECRET and SECRET not in result.output


def test_slacks_tokens_are_read_from_stdin(monkeypatch):
    monkeypatch.setattr(slack, "SlackApi", PipedSlack().api)

    result = runner.invoke(
        app, ["auth", "login", "slack", "--json", "--stdin", "--no-test", "--allow", "none"],
        input="xoxb-1\nxoxp-1\n")

    assert result.exit_code == 0, result.output
    assert [event["event"] for event in events(result)] == ["done"]


@pytest.mark.parametrize("argv", [["google"], ["slack"], ["slack", "--allow", "requests"]],
                         ids=" ".join)
def test_describe_is_one_document_and_saves_nothing(argv, monkeypatch):
    monkeypatch.setenv("KERYX_ACTOR", "service")  # it only reads, so a task may ask

    result = runner.invoke(app, ["auth", "login", *argv, "--describe", "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["name"] == argv[0]
    assert ConfigStore().stored() == {}


@pytest.mark.parametrize("argv", [["claude", "--describe", "--json"], ["google", "--describe"],
                                  ["slack", "--allow", "fax", "--describe", "--json"]],
                         ids=" ".join)
def test_describing_what_cannot_be_is_exit_2(argv):
    assert runner.invoke(app, ["auth", "login", *argv]).exit_code == 2


def test_signing_out_is_one_document():
    for name in ("google", "slack"):
        result = runner.invoke(app, ["auth", "logout", name, "--json"])

        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == {
            "name": name, "signed_in": False, "url": None,
            "message": f"{name.capitalize()} was not "
                       f"{'signed in' if name == 'google' else 'connected'}."}


def test_disconnecting_slack_says_the_app_is_the_owners_to_remove(settings):
    connected_slack(settings, "requests")

    result = runner.invoke(app, ["auth", "logout", "slack", "--json"])

    said = json.loads(result.stdout)
    assert said["message"].startswith("Slack is disconnected.") and said["url"] == slack.APPS_URL
    assert "SLACK_BOT_TOKEN" not in ConfigStore()._secrets()
