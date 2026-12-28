"""`keryx.phone`: the owner's Twilio numbers, where they point, and the tunnel — the one
implementation behind the wizard's phone section and `keryx phone`.

Twilio is a fake admin and the network a fake getter: nothing here leaves the process.
"""

import logging
import shutil
from dataclasses import dataclass, field

import httpx
import pytest

from keryx import doctor, phone
from keryx.notify.twilio_out import TwilioError, TwilioNumber

HOST = "keryx.example.com"
VOICE = f"https://{HOST}/twilio/voice"
STATUS = f"https://{HOST}/twilio/status"
NUMBER = "+15550001111"


@dataclass
class FakeAdmin:
    """A Twilio account: its name, its numbers, and every update it was asked for. `error`
    is raised by every call, `write_error` by the update alone."""

    numbers_: list[TwilioNumber] = field(
        default_factory=lambda: [TwilioNumber("PN1", NUMBER, None, None, "Office")]
    )
    name: str = "Ada's account"
    error: TwilioError | None = None
    write_error: TwilioError | None = None
    updates: list[tuple[str, str, str]] = field(default_factory=list)

    def account_name(self) -> str:
        if self.error:
            raise self.error
        return self.name

    def numbers(self) -> list[TwilioNumber]:
        if self.error:
            raise self.error
        return list(self.numbers_)

    def set_webhooks(self, number_sid: str, *, voice_url: str, status_url: str) -> None:
        if self.error or self.write_error:
            raise self.error or self.write_error
        self.updates.append((number_sid, voice_url, status_url))


# --- where a number points ---------------------------------------------------------------


def test_the_webhooks_for_a_hostname():
    assert phone.webhook_urls(HOST) == (VOICE, STATUS)


def test_a_number_matches_only_when_both_webhooks_point_here():
    assert phone.matches(TwilioNumber("PN1", NUMBER, VOICE, STATUS), HOST)
    assert phone.matches(TwilioNumber("PN1", NUMBER, VOICE + "/", STATUS + "/"), HOST)
    assert not phone.matches(TwilioNumber("PN1", NUMBER, VOICE, None), HOST)
    assert not phone.matches(TwilioNumber("PN1", NUMBER, "https://old.example/v", STATUS), HOST)
    assert not phone.matches(TwilioNumber("PN1", NUMBER, None, None), HOST)


def test_pointing_a_number_here_writes_both_webhooks_and_logs_it_masked(caplog):
    admin = FakeAdmin()

    with caplog.at_level(logging.INFO, logger="keryx.phone"):
        phone.point_here(admin, TwilioNumber("PN1", NUMBER, None, None), HOST)

    assert admin.updates == [("PN1", VOICE, STATUS)]
    assert NUMBER not in caplog.text
    assert "1111" in caplog.text


@pytest.mark.parametrize("host", ["good.example@evil.example", "keryx.example.com/x",
                                  "https://keryx.example.com"])
def test_pointing_a_number_at_a_host_that_is_not_a_hostname_is_refused_before_twilio(host):
    """The write's own boundary: whoever calls it, no URL is built from such a host."""
    admin = FakeAdmin()

    with pytest.raises(phone.Refused) as refused:
        phone.point_here(admin, TwilioNumber("PN1", NUMBER, None, None), host)

    assert str(refused.value) == phone.BAD_HOST
    assert admin.updates == []


# --- the account's numbers ---------------------------------------------------------------

SID = "AC0123456789abcdef0123456789abcdef"
TOKEN = "tok-planted-0123456789abcdef"


@pytest.fixture
def phoned(settings):
    """Settings with Twilio, a number and a hostname saved."""
    return settings.model_copy(update={
        "twilio_account_sid": SID, "twilio_auth_token": TOKEN, "twilio_number": NUMBER,
        "public_host": HOST,
    })


class Factory:
    """`(sid, token)` → the fake admin, recording each pair it was handed."""

    def __init__(self, admin: FakeAdmin | None = None) -> None:
        self.admin = admin or FakeAdmin()
        self.pairs: list[tuple[str, str]] = []

    def __call__(self, sid: str, token: str) -> FakeAdmin:
        self.pairs.append((sid, token))
        return self.admin


def test_the_numbers_name_the_account_and_where_each_points(phoned):
    factory = Factory(FakeAdmin(numbers_=[
        TwilioNumber("PN1", NUMBER, VOICE, STATUS, "Office"),
        TwilioNumber("PN2", "+15550002222", "https://demo.twilio.com/welcome/voice/", None,
                     "(555) 000-2222"),
    ]))

    report = phone.numbers_report(phoned, factory)

    assert report == {
        "account": "Ada's account",
        "numbers": [
            {"number": NUMBER, "friendly_name": "Office", "voice_url": VOICE,
             "points_here": True},
            {"number": "+15550002222", "friendly_name": "(555) 000-2222",
             "voice_url": "https://demo.twilio.com/welcome/voice/", "points_here": False},
        ],
        "error": None,
    }
    assert factory.pairs == [(SID, TOKEN)]


def test_a_number_points_here_by_both_webhooks_as_webhooks_compares_them(phoned):
    """The two screens agree: a number whose status callback goes elsewhere is not here."""
    factory = Factory(FakeAdmin(numbers_=[
        TwilioNumber("PN1", NUMBER, VOICE + "/", None, ""),
        TwilioNumber("PN2", "+15550002222", VOICE + "/", STATUS + "/", ""),
    ]))

    listed = phone.numbers_report(phoned, factory)["numbers"]

    assert [number["points_here"] for number in listed] == [False, True]


def test_without_a_hostname_no_number_points_here(phoned):
    bare = phoned.model_copy(update={"public_host": None})
    factory = Factory(FakeAdmin(numbers_=[TwilioNumber("PN1", NUMBER, VOICE, STATUS, "")]))

    assert phone.numbers_report(bare, factory)["numbers"][0]["points_here"] is False


@pytest.mark.parametrize(
    ("missing", "error"),
    [({"twilio_account_sid": None, "twilio_auth_token": None},
      "There's no TWILIO_ACCOUNT_SID or TWILIO_AUTH_TOKEN saved."),
     ({"twilio_auth_token": None}, "There's no TWILIO_AUTH_TOKEN saved.")],
)
def test_without_credentials_nobody_is_asked(phoned, missing, error):
    factory = Factory()

    report = phone.numbers_report(phoned.model_copy(update=missing), factory)

    assert report == {"account": None, "numbers": [], "error": error}
    assert factory.pairs == []


@pytest.mark.parametrize(
    ("error", "problem"),
    [(TwilioError(f"Authenticate {TOKEN} {NUMBER}", status=401),
      "Twilio didn't accept the account SID and auth token."),
     (TwilioError(TOKEN, status=500), "Twilio answered with HTTP 500."),
     (TwilioError(TOKEN, cause="ConnectionError"),
      "Keryx couldn't reach Twilio (ConnectionError)."),
     (RuntimeError(TOKEN), "Keryx couldn't reach Twilio (RuntimeError).")],
)
def test_a_twilio_failure_is_one_sentence_of_cause(phoned, error, problem):
    report = phone.numbers_report(phoned, Factory(FakeAdmin(error=error)))

    assert report == {"account": None, "numbers": [], "error": problem}


def test_the_numbers_are_never_logged_in_full(phoned, caplog):
    with caplog.at_level(logging.DEBUG):
        phone.numbers_report(phoned, Factory())
        phone.webhooks_report(phoned, Factory())
        phone.apply_webhooks(phoned, Factory())

    assert NUMBER not in caplog.text and TOKEN not in caplog.text


# --- the webhooks ------------------------------------------------------------------------


def test_webhooks_that_point_here_match(phoned):
    factory = Factory(FakeAdmin(numbers_=[TwilioNumber("PN1", NUMBER, VOICE, STATUS, "")]))

    assert phone.webhooks_report(phoned, factory) == {
        "number": NUMBER,
        "expected": {"voice_url": VOICE, "status_url": STATUS},
        "current": {"voice_url": VOICE, "status_url": STATUS},
        "matches": True,
        "error": None,
    }


def test_webhooks_that_point_elsewhere_do_not(phoned):
    old = "https://demo.twilio.com/welcome/voice/"
    factory = Factory(FakeAdmin(numbers_=[
        TwilioNumber("PN2", "+15550002222", VOICE, STATUS, ""),
        TwilioNumber("PN1", NUMBER, old, None, ""),
    ]))

    report = phone.webhooks_report(phoned, factory)

    assert report["current"] == {"voice_url": old, "status_url": None}
    assert (report["matches"], report["error"]) == (False, None)
    assert factory.admin.updates == []


def test_without_a_number_there_is_nothing_to_compare(phoned):
    factory = Factory()

    report = phone.webhooks_report(phoned.model_copy(update={"twilio_number": None}), factory)

    assert report == {
        "number": None,
        "expected": {"voice_url": VOICE, "status_url": STATUS},
        "current": None,
        "matches": False,
        "error": "There's no TWILIO_NUMBER saved.",
    }
    assert factory.pairs == []


def test_without_a_hostname_nothing_is_expected_but_the_number_is_read(phoned):
    bare = phoned.model_copy(update={"public_host": None})

    report = phone.webhooks_report(bare, Factory())

    assert report["expected"] == {"voice_url": None, "status_url": None}
    assert report["current"] == {"voice_url": None, "status_url": None}
    assert report["matches"] is False
    assert report["error"] == "There's no PUBLIC_HOST saved, so there's nowhere to point it."


def test_a_number_not_on_the_account_is_said_without_it(phoned):
    factory = Factory(FakeAdmin(numbers_=[TwilioNumber("PN2", "+15550002222", None, None, "")]))

    report = phone.webhooks_report(phoned, factory)

    assert report["current"] is None and report["matches"] is False
    assert report["error"] == "TWILIO_NUMBER isn't one of this Twilio account's numbers."


def test_a_webhook_read_twilio_refuses_is_one_sentence(phoned):
    factory = Factory(FakeAdmin(error=TwilioError(TOKEN, status=401)))

    report = phone.webhooks_report(phoned, factory)

    assert report["current"] is None and report["matches"] is False
    assert report["error"] == "Twilio didn't accept the account SID and auth token."


# --- pointing it here ------------------------------------------------------------------------


def test_applying_points_the_saved_number_here(phoned):
    factory = Factory(FakeAdmin(numbers_=[
        TwilioNumber("PN2", "+15550002222", None, None, ""),
        TwilioNumber("PN1", NUMBER, "https://old.example/v", None, ""),
    ]))

    assert phone.apply_webhooks(phoned, factory) == {"applied": True, "number": NUMBER}
    assert factory.admin.updates == [("PN1", VOICE, STATUS)]
    assert factory.pairs == [(SID, TOKEN)]


@pytest.mark.parametrize(
    ("missing", "why"),
    [({"twilio_auth_token": None}, "There's no TWILIO_AUTH_TOKEN saved."),
     ({"twilio_number": None}, "There's no TWILIO_NUMBER saved."),
     ({"public_host": None}, "There's no PUBLIC_HOST saved, so there's nowhere to point it.")],
)
def test_applying_with_something_missing_is_refused_before_twilio(phoned, missing, why):
    factory = Factory()

    with pytest.raises(phone.Refused, match=f"^{why}$"):
        phone.apply_webhooks(phoned.model_copy(update=missing), factory)

    assert factory.pairs == []


@pytest.mark.parametrize(
    "admin",
    [FakeAdmin(write_error=TwilioError(f"{TOKEN} {NUMBER}", status=403)),
     FakeAdmin(error=TwilioError(TOKEN, status=401))],
)
def test_twilio_refusing_the_change_is_a_failure_of_one_sentence(phoned, admin):
    with pytest.raises(phone.Failed) as failed:
        phone.apply_webhooks(phoned, Factory(admin))

    assert str(failed.value) == "Twilio didn't accept the account SID and auth token."
    assert admin.updates == []


def test_applying_to_a_number_not_on_the_account_fails(phoned):
    factory = Factory(FakeAdmin(numbers_=[]))

    with pytest.raises(phone.Failed,
                       match="^TWILIO_NUMBER isn't one of this Twilio account's numbers.$"):
        phone.apply_webhooks(phoned, factory)


# --- the tunnel --------------------------------------------------------------------------


class FakeGet:
    def __init__(self, status=200, body=None, raises=None):
        self.status, self.body, self.raises = status, body, raises
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.raises is not None:
            raise self.raises
        return httpx.Response(self.status, json=self.body if self.body is not None else {})


def which(*found):
    paths = {name: f"/opt/homebrew/bin/{name}" for name in found}
    return lambda name: paths.get(name)


def units_with(tunnel_installed):
    def status(settings):
        return {"manager": "launchd", "units": {
            "tunnel": {"installed": tunnel_installed, "active": tunnel_installed}}}
    return status


def test_no_tunnel_and_no_hostname_asks_nothing(settings):
    get = FakeGet()

    report = phone.tunnel_report(settings, which=which(), get=get, unit_status=units_with(False))

    assert report == {"kind": None, "binary": None, "public_host": None,
                      "unit_installed": False, "reachable": None, "error": None,
                      "install_url": phone.DOWNLOADS["cloudflared"], "signed_in": None,
                      "hostname": None}
    assert get.calls == []


def test_where_to_get_the_tunnel_is_said_only_while_there_is_none(settings):
    """A link the app opens, not a command it would have to show."""
    found = phone.tunnel_report(settings, which=which("cloudflared"), get=FakeGet(),
                                unit_status=units_with(True))

    assert "install_url" in found and found["install_url"] is None


@pytest.mark.parametrize(
    ("found", "kind"),
    [(("ngrok",), "ngrok"), (("cloudflared",), "cloudflared"),
     (("ngrok", "cloudflared"), "cloudflared")],
)
def test_the_tunnel_is_found_as_doctor_finds_it(settings, found, kind):
    report = phone.tunnel_report(settings, which=which(*found), get=FakeGet(),
                                 unit_status=units_with(True))

    assert (report["kind"], report["binary"]) == (kind, f"/opt/homebrew/bin/{kind}")
    assert report["unit_installed"] is True


def test_on_a_mac_only_ngrok_is_the_tunnel(settings, monkeypatch):
    """What `keryx service install` runs there: cloudflared would leave it with none."""
    monkeypatch.setattr(doctor, "PLATFORM", "darwin")

    report = phone.tunnel_report(settings, which=which("cloudflared"), get=FakeGet(),
                                 unit_status=units_with(False))
    assert (report["kind"], report["install_url"]) == (None, "https://ngrok.com/download")

    report = phone.tunnel_report(settings, which=which("cloudflared", "ngrok"), get=FakeGet(),
                                 unit_status=units_with(False))
    assert (report["kind"], report["signed_in"]) == ("ngrok", False)


# --- ngrok's sign-in ---

TOKEN = "2abcDEFghiJKLmnoPQRstu_4VwXyZ0123456789ab"


@pytest.mark.parametrize(("before", "kept"), [
    (None, 'version: "3"'),
    ('version: "3"\n', 'version: "3"'),
    ('version: 3\nagent:\n  log_level: warn\n', "  log_level: warn"),
    ('version: "3"\nagent:\n    authtoken: old_old_old_old_old_old\n    region: eu\n',
     "    region: eu"),
    ('version: "2"\ntunnels:\n  blog:\n    addr: 3000\n', "    addr: 3000"),
    ('version: "2"\nauthtoken: old_old_old_old_old_old\nregion: us\n', "region: us"),
])
def test_ngroks_token_is_saved_in_its_own_file_and_the_rest_is_kept(monkeypatch, before, kept):
    monkeypatch.setattr(doctor, "PLATFORM", "darwin")
    path = phone.Path.home() / "Library/Application Support/ngrok/ngrok.yml"
    if before is not None:
        path.parent.mkdir(parents=True)
        path.write_text(before)
    assert phone.ngrok_signed_in() is ("authtoken" in (before or ""))

    phone.save_ngrok_token(f"{TOKEN}\n")

    text = path.read_text()
    assert phone.ngrok_signed_in() and phone._ngrok_token(text) == TOKEN
    assert kept in text.splitlines() and "old_old" not in text and text.count(TOKEN) == 1
    assert path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("before", [
    "agent: {log_level: warn}\nversion: 3\n", "not a mapping at all\n", "\xff\xfe"])
def test_an_ngrok_file_that_cannot_be_edited_for_sure_is_left_alone(before):
    path = phone.xdg_home("config") / "ngrok" / "ngrok.yml"
    path.parent.mkdir(parents=True)
    path.write_bytes(before.encode("latin-1"))

    with pytest.raises(phone.Refused):
        phone.save_ngrok_token(TOKEN)
    assert path.read_bytes() == before.encode("latin-1")


@pytest.mark.parametrize("typed", ["", "short", f"{TOKEN}\nagent:", "$(id) aaaaaaaaaaaaaaaaaaaaa"])
def test_what_is_no_token_never_reaches_ngroks_file(typed):
    with pytest.raises(phone.Refused, match="isn't an ngrok authtoken"):
        phone.save_ngrok_token(typed)
    assert not phone._ngrok_config().exists()


def test_reachable_is_keryx_answering_through_the_hostname(phoned):
    get = FakeGet(body={"ok": True, "live_sessions": 0})

    report = phone.tunnel_report(phoned, which=which("ngrok"), get=get,
                                 unit_status=units_with(True))

    assert (report["public_host"], report["reachable"]) == (HOST, True)
    assert get.calls == [(f"https://{HOST}/health",
                          {"timeout": 3.0, "follow_redirects": False})]


@pytest.mark.parametrize(
    "get",
    [FakeGet(status=502), FakeGet(status=404, body={"error": "ERR_NGROK_3200"}),
     FakeGet(body={"something": "else"}), FakeGet(raises=httpx.ConnectTimeout("slow"))],
)
def test_a_hostname_that_does_not_answer_as_keryx_is_not_reachable(phoned, get):
    report = phone.tunnel_report(phoned, which=which(), get=get, unit_status=units_with(False))

    assert report["reachable"] is False


def test_the_real_detection_asks_path_and_the_units(phoned, monkeypatch):
    from keryx import units

    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(units, "status", units_with(True))

    report = phone.tunnel_report(phoned, get=FakeGet(body={"ok": True}))

    assert report["kind"] is None and report["unit_installed"] is True


# --- the hostname the tunnel already knows -------------------------------------------------

CLOUDFLARED_CONFIG = """\
tunnel: 6ff42ae2-765d-4adf-8112-31c55c1551ef
credentials-file: /Users/ada/.cloudflared/6ff42ae2.json

ingress:
  # the blog, on another port
  - hostname: blog.example.com
    service: http://localhost:3000
  - hostname: "Keryx.Example.com"   # Keryx's own
    service: http://127.0.0.1:{port}
    originRequest:
      noTLSVerify: true
  - service: http_status:404
"""


def cloudflared_config(text: str, name: str = "config.yml"):
    path = phone.Path.home() / ".cloudflared" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def ngrok_config(text: str):
    path = phone.xdg_home("config") / "ngrok" / "ngrok.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_cloudflareds_ingress_for_keryxs_port_is_the_hostname(settings):
    cloudflared_config(CLOUDFLARED_CONFIG.format(port=settings.port))

    assert phone.tunnel_hostname(settings, "cloudflared") == "keryx.example.com"


def test_without_a_rule_for_keryxs_port_there_is_no_hostname(settings):
    """Another rule's hostname is another site's: offered as Keryx's, the phone would be
    pointed at it."""
    cloudflared_config("ingress:\n  - hostname: 'calls.example.org'\n"
                       "    service: http://localhost:9999\n  - service: http_status:404\n",
                       name="config.yaml")

    assert phone.tunnel_hostname(settings, "cloudflared") is None


def test_a_rule_for_keryxs_port_on_another_machine_is_not_keryx(settings):
    cloudflared_config("ingress:\n  - hostname: nas.example.org\n"
                       f"    service: http://192.168.1.20:{settings.port}\n")

    assert phone.tunnel_hostname(settings, "cloudflared") is None


def test_a_rule_listed_at_the_keys_own_indent_is_read(settings):
    cloudflared_config("tunnel: keryx\ningress:\n- hostname: keryx.example.com\n"
                       f"  service: http://localhost:{settings.port}\n- service: http_status:404\n")

    assert phone.tunnel_hostname(settings, "cloudflared") == "keryx.example.com"


@pytest.mark.parametrize("text", [
    "ingress:\n  - hostname: '*.example.com'\n    service: http://localhost:8080\n",
    "ingress:\n  - service: http_status:404\n",
    "tunnel: keryx\n",
    "ingress: [{hostname: \"\x00\"}]\n",
    "",
])
def test_no_bare_hostname_in_cloudflareds_config_is_none(settings, text):
    cloudflared_config(text)

    assert phone.tunnel_hostname(settings, "cloudflared") is None


def test_a_config_that_will_not_read_is_none_and_never_raises(settings):
    (phone.Path.home() / ".cloudflared" / "config.yml").mkdir(parents=True)  # not a file
    ngrok_config("")
    (phone.xdg_home("config") / "ngrok" / "ngrok.yml").write_bytes(b"domain: \xff\xfe.com\n")

    assert phone.tunnel_hostname(settings, "cloudflared") is None
    assert phone.tunnel_hostname(settings, "ngrok") is None


def test_a_service_that_is_no_address_is_passed_over(settings):
    cloudflared_config("ingress:\n  - hostname: odd.example.com\n"
                       "    service: http://localhost:99999\n"
                       "  - hostname: keryx.example.com\n"
                       f"    service: http://localhost:{settings.port}\n")

    assert phone.tunnel_hostname(settings, "cloudflared") == "keryx.example.com"


def test_a_reader_that_fails_is_a_hostname_not_found(settings, monkeypatch):
    cloudflared_config(CLOUDFLARED_CONFIG.format(port=settings.port))

    def broken(text, port):
        raise RuntimeError("a config nobody foresaw")

    monkeypatch.setattr(phone, "_cloudflared_hostname", broken)

    assert phone.tunnel_hostname(settings, "cloudflared") is None


def test_a_config_too_big_to_be_one_is_not_read(settings, monkeypatch):
    monkeypatch.setattr(phone, "MAX_TUNNEL_CONFIG_BYTES", 16)
    cloudflared_config(CLOUDFLARED_CONFIG.format(port=settings.port))

    assert phone.tunnel_hostname(settings, "cloudflared") is None


def test_of_several_ngrok_tunnels_the_one_for_keryxs_port_is_taken(settings):
    ngrok_config('version: "2"\nauthtoken: 2abcSECRETtoken\ntunnels:\n'
                 "  blog:\n    proto: http\n    addr: 3000\n    domain: blog.ngrok.app\n"
                 "  keryx:\n    proto: http\n    addr: localhost:8080  # the phone\n"
                 "    hostname: keryx-old.ngrok.io\n")

    assert phone.tunnel_hostname(settings, "ngrok") == "keryx-old.ngrok.io"


def test_an_ngrok_config_with_no_tunnel_for_keryxs_port_is_none(settings):
    ngrok_config("tunnels:\n  blog:\n    addr: 3000\n    domain: blog.ngrok.app\n")

    assert phone.tunnel_hostname(settings, "ngrok") is None


def test_an_https_upstream_is_never_taken_for_the_public_url(settings):
    """v3: `upstream.url` is where the traffic goes. An endpoint whose upstream is
    elsewhere is not Keryx's, and an upstream's own https URL is never its hostname."""
    ngrok_config("version: 3\nendpoints:\n"
                 "  - name: api\n    upstream:\n      url: https://api.example.com\n"
                 "  - name: blog\n    url: https://blog.ngrok.dev\n"
                 "    upstream:\n      url: 3000\n"
                 "  - name: keryx\n    upstream:\n      url: https://localhost:8080\n"
                 "    url: https://keryx-ada.ngrok.dev\n")

    assert phone.tunnel_hostname(settings, "ngrok") == "keryx-ada.ngrok.dev"
    ngrok_config("version: 3\nendpoints:\n"
                 "  - name: api\n    upstream:\n      url: https://api.example.com\n")
    assert phone.tunnel_hostname(settings, "ngrok") is None


@pytest.mark.parametrize("text", [
    "tunnels: {keryx: {addr: 8080, domain: keryx.ngrok.app}}\n",  # flow style: not read
    "tunnels:\n  keryx\n    addr: 8080\n",  # not a mapping
    "- just\n- a list\n",
])
def test_an_ngrok_config_of_another_shape_is_none(settings, text):
    ngrok_config(text)

    assert phone.tunnel_hostname(settings, "ngrok") is None


def test_a_hash_inside_quotes_is_no_comment(settings):
    ngrok_config("tunnels:\n  keryx:\n    addr: '8080'\n"
                 "    metadata: \"#1 tunnel\"\n    domain: \"keryx.ngrok.app\" # ours\n")

    assert phone.tunnel_hostname(settings, "ngrok") == "keryx.ngrok.app"


def test_the_reader_takes_block_yaml_as_tunnels_write_it():
    text = ("# cloudflared\ntunnel: keryx\ningress:\n  -\n    hostname: a.example.com\n"
            "    service: http://localhost:8080\n  - - nested\n  - plain\n"
            "  - hostname: b.example.com\nempty:\n'quoted key': \"x # y\"\n")

    assert phone._yaml(text) == {
        "tunnel": "keryx",
        "ingress": [{"hostname": "a.example.com", "service": "http://localhost:8080"},
                    ["nested"], "plain", {"hostname": "b.example.com"}],
        "empty": None,
        "quoted key": "x # y",
    }


def test_a_rule_with_no_service_and_a_tunnel_with_no_domain_name_nothing(settings):
    cloudflared_config("ingress:\n  - hostname: keryx.example.com\n")
    ngrok_config("tunnels:\n  keryx:\n    addr: 8080\n    proto: http\n")

    assert phone.tunnel_hostname(settings, "cloudflared") is None
    assert phone.tunnel_hostname(settings, "ngrok") is None


def test_ngroks_reserved_domain_is_the_hostname(settings):
    ngrok_config('version: "2"\nauthtoken: 2abcSECRETtoken\ntunnels:\n  keryx:\n'
                 "    proto: http\n    addr: 8080\n    domain: keryx.ngrok.app\n")

    assert phone.tunnel_hostname(settings, "ngrok") == "keryx.ngrok.app"


def test_ngroks_v3_endpoint_url_is_the_hostname_and_its_upstream_is_not(settings):
    ngrok_config("version: 3\nagent:\n  authtoken: 2abcSECRETtoken\nendpoints:\n"
                 "  - name: keryx\n    upstream:\n      url: http://localhost:8080\n"
                 "    url: https://keryx-ada.ngrok.dev\n")

    assert phone.tunnel_hostname(settings, "ngrok") == "keryx-ada.ngrok.dev"


def test_an_ngrok_config_with_no_reserved_domain_is_none(settings):
    ngrok_config("version: 3\nagent:\n  authtoken: 2abcSECRETtoken\nendpoints:\n"
                 "  - name: keryx\n    upstream:\n      url: 8080\n")

    assert phone.tunnel_hostname(settings, "ngrok") is None


def test_the_tunnel_found_is_asked_first_and_none_found_asks_both(settings):
    cloudflared_config(CLOUDFLARED_CONFIG.format(port=settings.port))
    ngrok_config("tunnels:\n  keryx:\n    addr: 8080\n    domain: keryx.ngrok.app\n")

    assert phone.tunnel_hostname(settings, "ngrok") == "keryx.ngrok.app"
    assert phone.tunnel_hostname(settings, "cloudflared") == "keryx.example.com"
    assert phone.tunnel_hostname(settings, None) == "keryx.example.com"


def test_the_system_wide_cloudflared_config_is_read_too(settings, tmp_path, monkeypatch):
    system = tmp_path / "etc-cloudflared"
    system.mkdir()
    (system / "config.yml").write_text("ingress:\n  - hostname: keryx.example.net\n"
                                       f"    service: http://localhost:{settings.port}\n")
    monkeypatch.setattr(phone, "CLOUDFLARED_SYSTEM_DIRS", (system,))

    assert phone.tunnel_hostname(settings, "cloudflared") == "keryx.example.net"


def test_the_report_carries_the_hostname_the_tunnel_knows(settings):
    cloudflared_config(CLOUDFLARED_CONFIG.format(port=settings.port))

    report = phone.tunnel_report(settings, which=which("cloudflared"), get=FakeGet(),
                                 unit_status=units_with(True))

    assert report["hostname"] == "keryx.example.com"
    assert report["public_host"] is None  # a suggestion: nothing is saved from it


def test_the_real_admin_carries_the_credentials_in_its_auth_and_a_timeout():
    admin = phone.rest_admin(SID, TOKEN)
    client = admin._client

    assert (client.username, client.password) == (SID, TOKEN)
    assert client.http_client.timeout == phone.TIMEOUT_S


def test_the_real_admin_never_reaches_twilio_from_a_test(phoned):
    """The suite's guard: a missed fake is Twilio unreachable, never a request."""
    report = phone.numbers_report(phoned)

    assert report["error"] == "Keryx couldn't reach Twilio (AssertionError)."


# --- a hostname that is not one ----------------------------------------------------------

#: What the settings tab can save as PUBLIC_HOST, none of it a bare hostname: a scheme, a
#: path, credentials, a fragment, a control character.
NOT_HOSTS = [
    "https://keryx.ngrok.app", "keryx.example.com/twilio", "evil.example@keryx.example.com",
    "keryx.example.com#x", "keryx.example.com\nx", "keryx.example.com\x00",
]
BAD_HOST = "PUBLIC_HOST isn't a bare hostname: just the name, no https:// and no path."


@pytest.mark.parametrize("host", NOT_HOSTS)
def test_applying_to_a_host_that_is_not_a_hostname_is_refused_before_twilio(phoned, host):
    factory = Factory()

    with pytest.raises(phone.Refused) as refused:
        phone.apply_webhooks(phoned.model_copy(update={"public_host": host}), factory)

    assert str(refused.value) == BAD_HOST
    assert factory.pairs == [] and factory.admin.updates == []


@pytest.mark.parametrize("host", NOT_HOSTS)
def test_webhooks_for_a_host_that_is_not_a_hostname_expect_nothing(phoned, host):
    report = phone.webhooks_report(phoned.model_copy(update={"public_host": host}), Factory())

    assert report["expected"] == {"voice_url": None, "status_url": None}
    assert report["matches"] is False
    assert report["error"] == BAD_HOST


@pytest.mark.parametrize("host", NOT_HOSTS)
def test_numbers_for_a_host_that_is_not_a_hostname_point_nowhere(phoned, host):
    factory = Factory(FakeAdmin(numbers_=[TwilioNumber("PN1", NUMBER, VOICE, STATUS, "")]))

    report = phone.numbers_report(phoned.model_copy(update={"public_host": host}), factory)

    assert report["numbers"][0]["points_here"] is False


@pytest.mark.parametrize("host", NOT_HOSTS)
def test_the_tunnel_for_a_host_that_is_not_a_hostname_asks_nothing(phoned, host):
    get = FakeGet()

    report = phone.tunnel_report(phoned.model_copy(update={"public_host": host}),
                                 which=which(), get=get, unit_status=units_with(False))

    assert (report["reachable"], report["error"]) == (False, BAD_HOST)
    assert get.calls == []


def test_a_url_httpx_will_not_take_is_not_reachable(phoned):
    report = phone.tunnel_report(phoned, which=which(), get=FakeGet(
        raises=httpx.InvalidURL("bad")), unit_status=units_with(False))

    assert (report["reachable"], report["error"]) == (False, None)


def test_the_wizard_checks_the_hostname_with_the_same_rule():
    from keryx.setup import phone as section

    assert section.hostname_problem is phone.hostname_problem


def test_the_wizard_asks_twilio_through_the_same_admin(monkeypatch):
    from keryx.setup.context import Probes

    built = []
    monkeypatch.setattr(phone, "rest_admin", lambda sid, token: built.append((sid, token)))

    Probes().twilio(SID, TOKEN)

    assert built == [(SID, TOKEN)]
