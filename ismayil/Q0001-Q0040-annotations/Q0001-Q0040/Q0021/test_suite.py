import hashlib
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from email.utils import parsedate_to_datetime

import pytest
from flask import Flask
from flask import Response
from flask import session
from flask.json.tag import TaggedJSONSerializer
from flask.sessions import SecureCookieSession
from flask.sessions import SecureCookieSessionInterface
from itsdangerous import BadSignature
from itsdangerous import URLSafeTimedSerializer


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test-secret", TESTING=True)

    @app.get("/noop")
    def noop():
        return "noop"

    @app.get("/write")
    def write():
        session["user"] = "ada"
        session["visits"] = 3
        return "written"

    @app.get("/read")
    def read():
        return {
            "user": session.get("user"),
            "visits": session.get("visits"),
            "permanent": session.permanent,
        }

    @app.post("/clear")
    def clear():
        session.clear()
        return "cleared"

    return app


@pytest.fixture
def interface():
    return SecureCookieSessionInterface()


def _parse_set_cookie(header):
    parts = [part.strip() for part in header.split(";")]
    name, value = parts[0].split("=", 1)
    attributes = {}
    flags = set()

    for part in parts[1:]:
        if "=" in part:
            key, item_value = part.split("=", 1)
            attributes[key.lower()] = item_value
        else:
            flags.add(part.lower())

    return name, value, attributes, flags


def _only_set_cookie(response):
    headers = response.headers.getlist("Set-Cookie")
    assert len(headers) == 1
    return headers[0]


def _vary_names(response):
    return {
        item.strip().lower()
        for header in response.headers.getlist("Vary")
        for item in header.split(",")
        if item.strip()
    }


def _configure_cookie_options(app):
    app.config.update(
        SESSION_COOKIE_NAME="account_session",
        SESSION_COOKIE_DOMAIN="example.test",
        SESSION_COOKIE_PATH="/account",
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_PARTITIONED=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_HTTPONLY=False,
    )


def test_client_workflow_writes_reads_and_deletes_signed_cookie(app):
    client = app.test_client()

    noop = client.get("/noop")
    assert noop.status_code == 200
    assert noop.headers.getlist("Set-Cookie") == []
    assert _vary_names(noop) == set()

    empty_read = client.get("/read")
    assert empty_read.get_json() == {
        "user": None,
        "visits": None,
        "permanent": False,
    }
    assert empty_read.headers.getlist("Set-Cookie") == []
    assert _vary_names(empty_read) == {"cookie"}

    written = client.get("/write")
    assert written.status_code == 200
    name, value, attributes, flags = _parse_set_cookie(
        _only_set_cookie(written)
    )
    assert name == "session"
    assert attributes == {"path": "/"}
    assert flags == {"httponly"}
    assert _vary_names(written) == {"cookie"}

    serializer = app.session_interface.get_signing_serializer(app)
    assert serializer is not None
    assert serializer.loads(value) == {"user": "ada", "visits": 3}

    read = client.get("/read")
    assert read.get_json() == {
        "user": "ada",
        "visits": 3,
        "permanent": False,
    }
    assert read.headers.getlist("Set-Cookie") == []
    assert _vary_names(read) == {"cookie"}

    cleared = client.post("/clear")
    assert cleared.status_code == 200
    name, value, attributes, flags = _parse_set_cookie(
        _only_set_cookie(cleared)
    )
    assert name == "session"
    assert value == ""
    assert attributes["path"] == "/"
    assert attributes["max-age"] == "0"
    assert parsedate_to_datetime(attributes["expires"]) == datetime(
        1970, 1, 1, tzinfo=timezone.utc
    )
    assert flags == {"httponly"}
    assert _vary_names(cleared) == {"cookie"}

    after_clear = client.get("/read")
    assert after_clear.get_json() == {
        "user": None,
        "visits": None,
        "permanent": False,
    }
    assert after_clear.headers.getlist("Set-Cookie") == []
    assert _vary_names(after_clear) == {"cookie"}


def test_client_ignores_cookie_with_invalid_signature(app):
    response = app.test_client().get(
        "/read", headers={"Cookie": "session=not-a-valid-signed-cookie"}
    )

    assert response.status_code == 200
    assert response.get_json() == {
        "user": None,
        "visits": None,
        "permanent": False,
    }
    assert response.headers.getlist("Set-Cookie") == []
    assert _vary_names(response) == {"cookie"}


@pytest.mark.parametrize(
    ("data", "accessed", "expect_vary"),
    [
        ({}, False, False),
        ({}, True, True),
        ({"user": "ada"}, False, False),
        ({"user": "ada"}, True, True),
    ],
)
def test_save_session_skips_unmodified_cookie_but_tracks_access(
    app, interface, data, accessed, expect_vary
):
    # These early-return paths must not attempt to sign the session.
    app.secret_key = None
    session_data = SecureCookieSession(data)
    session_data.modified = False
    session_data.accessed = accessed
    response = Response()

    interface.save_session(app, session_data, response)

    assert response.headers.getlist("Set-Cookie") == []
    assert _vary_names(response) == ({"cookie"} if expect_vary else set())


def test_modified_empty_session_deletes_cookie_with_all_options_without_secret(
    app, interface
):
    _configure_cookie_options(app)
    app.secret_key = None
    session_data = SecureCookieSession()
    session_data.modified = True
    session_data.accessed = False
    response = Response()

    interface.save_session(app, session_data, response)

    name, value, attributes, flags = _parse_set_cookie(
        _only_set_cookie(response)
    )
    assert name == "account_session"
    assert value == ""
    assert attributes["domain"] == "example.test"
    assert attributes["path"] == "/account"
    assert attributes["samesite"] == "Strict"
    assert attributes["max-age"] == "0"
    assert parsedate_to_datetime(attributes["expires"]) == datetime(
        1970, 1, 1, tzinfo=timezone.utc
    )
    assert flags == {"secure", "partitioned"}
    assert _vary_names(response) == {"cookie"}


def test_save_session_uses_cookie_helpers_and_signs_payload(app, interface):
    _configure_cookie_options(app)

    assert interface.get_cookie_name(app) == "account_session"
    assert interface.get_cookie_domain(app) == "example.test"
    assert interface.get_cookie_path(app) == "/account"
    assert interface.get_cookie_secure(app) is True
    assert interface.get_cookie_partitioned(app) is True
    assert interface.get_cookie_samesite(app) == "Strict"
    assert interface.get_cookie_httponly(app) is False

    session_data = SecureCookieSession({"user": "ada", "admin": True})
    session_data.modified = True
    session_data.accessed = False
    response = Response(headers={"Vary": "Accept-Encoding"})

    interface.save_session(app, session_data, response)

    name, value, attributes, flags = _parse_set_cookie(
        _only_set_cookie(response)
    )
    assert name == "account_session"
    assert attributes == {
        "domain": "example.test",
        "path": "/account",
        "samesite": "Strict",
    }
    assert flags == {"secure", "partitioned"}
    assert _vary_names(response) == {"accept-encoding", "cookie"}

    serializer = interface.get_signing_serializer(app)
    assert serializer is not None
    assert serializer.loads(value) == {"user": "ada", "admin": True}


@pytest.mark.parametrize(
    ("configured_path", "application_root", "expected"),
    [
        (None, "/root", "/root"),
        ("", "/root", "/root"),
        ("/explicit", "/root", "/explicit"),
    ],
)
def test_cookie_path_prefers_explicit_path_then_application_root(
    app, interface, configured_path, application_root, expected
):
    app.config["SESSION_COOKIE_PATH"] = configured_path
    app.config["APPLICATION_ROOT"] = application_root

    assert interface.get_cookie_path(app) == expected


def test_cookie_domain_does_not_fall_back_to_server_name(app, interface):
    app.config["SERVER_NAME"] = "example.test"
    app.config["SESSION_COOKIE_DOMAIN"] = None

    assert interface.get_cookie_domain(app) is None


@pytest.mark.parametrize(
    ("modified", "permanent", "refresh", "expected"),
    [
        (False, False, False, False),
        (False, False, True, False),
        (True, False, False, True),
        (False, True, False, False),
        (False, True, True, True),
        (True, True, False, True),
    ],
)
def test_should_set_cookie_precedence(
    app, interface, modified, permanent, refresh, expected
):
    data = {"user": "ada"}
    if permanent:
        data["_permanent"] = True

    session_data = SecureCookieSession(data)
    session_data.modified = modified
    app.config["SESSION_REFRESH_EACH_REQUEST"] = refresh

    assert interface.should_set_cookie(app, session_data) is expected


def test_permanent_session_expiration_and_refresh_behavior(app, interface):
    lifetime = timedelta(hours=3)
    app.config["PERMANENT_SESSION_LIFETIME"] = lifetime
    app.config["SESSION_REFRESH_EACH_REQUEST"] = True

    regular = SecureCookieSession({"user": "ada"})
    assert interface.get_expiration_time(app, regular) is None

    permanent = SecureCookieSession({"user": "ada", "_permanent": True})
    permanent.modified = False
    permanent.accessed = False

    lower = datetime.now(timezone.utc) + lifetime
    expiration = interface.get_expiration_time(app, permanent)
    upper = datetime.now(timezone.utc) + lifetime
    assert expiration is not None
    assert expiration.tzinfo is timezone.utc
    assert lower <= expiration <= upper

    before_save = datetime.now(timezone.utc)
    response = Response()
    interface.save_session(app, permanent, response)
    after_save = datetime.now(timezone.utc)

    _, value, attributes, _ = _parse_set_cookie(_only_set_cookie(response))
    cookie_expiration = parsedate_to_datetime(attributes["expires"])
    assert (
        before_save + lifetime - timedelta(seconds=1)
        <= cookie_expiration
        <= after_save + lifetime
    )
    assert "max-age" not in attributes

    serializer = interface.get_signing_serializer(app)
    assert serializer is not None
    assert serializer.loads(value) == {"user": "ada", "_permanent": True}

    app.config["SESSION_REFRESH_EACH_REQUEST"] = False
    unrefreshed = Response()
    interface.save_session(app, permanent, unrefreshed)
    assert unrefreshed.headers.getlist("Set-Cookie") == []


def test_signing_serializer_wire_format_and_secret_fallbacks(app, interface):
    app.secret_key = None
    app.config["SECRET_KEY_FALLBACKS"] = ["fallback-only"]
    assert interface.get_signing_serializer(app) is None

    app.secret_key = "old-secret"
    app.config["SECRET_KEY_FALLBACKS"] = None
    old_serializer = interface.get_signing_serializer(app)
    assert isinstance(old_serializer, URLSafeTimedSerializer)

    def sha1(data=b""):
        return hashlib.sha1(data, usedforsecurity=False)

    reference = URLSafeTimedSerializer(
        "old-secret",
        salt="cookie-session",
        serializer=TaggedJSONSerializer(),
        signer_kwargs={"key_derivation": "hmac", "digest_method": sha1},
    )
    payload = {
        "user": "ada",
        "roles": {"admin", "ops"},
        "pair": ("x", 1),
    }

    reference_token = reference.dumps(payload)
    assert old_serializer.loads(reference_token) == payload

    old_token = old_serializer.dumps(payload)
    assert reference.loads(old_token) == payload

    app.secret_key = "new-secret"
    app.config["SECRET_KEY_FALLBACKS"] = ["old-secret"]
    rotated = interface.get_signing_serializer(app)
    assert rotated is not None
    assert rotated.loads(old_token) == payload

    current_token = rotated.dumps(payload)
    assert rotated.loads(current_token) == payload
    with pytest.raises(BadSignature):
        old_serializer.loads(current_token)
