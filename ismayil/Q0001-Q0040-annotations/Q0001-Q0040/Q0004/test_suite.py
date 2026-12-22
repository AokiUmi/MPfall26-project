from datetime import timedelta

import pytest
from flask import Flask
from flask import request
from flask import session
from flask.sessions import SecureCookieSession
from flask.sessions import SecureCookieSessionInterface
from itsdangerous import URLSafeTimedSerializer


def _make_app(secret_key: str | bytes | None = "current-secret") -> Flask:
    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        SECRET_KEY=secret_key,
        SECRET_KEY_FALLBACKS=None,
    )
    return app


def _open_cookie_session(
    app: Flask,
    interface: SecureCookieSessionInterface,
    cookie_value: str | None,
) -> SecureCookieSession | None:
    headers = {}

    if cookie_value is not None:
        cookie_name = interface.get_cookie_name(app)
        headers["Cookie"] = f"{cookie_name}={cookie_value}"

    with app.test_request_context("/", headers=headers):
        return interface.open_session(app, request)


@pytest.mark.parametrize("secret_key", [None, "", b""])
def test_open_session_without_secret_key_returns_none(secret_key):
    app = _make_app(secret_key)
    interface = SecureCookieSessionInterface()

    assert interface.get_signing_serializer(app) is None

    with app.test_request_context("/", headers={"Cookie": "session=anything"}):
        assert interface.open_session(app, request) is None


@pytest.mark.parametrize("cookie_value", [None, ""])
def test_open_session_without_cookie_returns_new_empty_session(cookie_value):
    app = _make_app()
    interface = SecureCookieSessionInterface()

    opened = _open_cookie_session(app, interface, cookie_value)

    assert isinstance(opened, SecureCookieSession)
    assert dict(opened) == {}
    assert opened.modified is False


def test_open_session_verifies_cookie_and_uses_configured_cookie_name():
    app = _make_app()
    app.config["SESSION_COOKIE_NAME"] = "account_session"
    interface = SecureCookieSessionInterface()

    assert interface.get_cookie_name(app) == "account_session"

    serializer = interface.get_signing_serializer(app)
    assert isinstance(serializer, URLSafeTimedSerializer)

    payload = {
        "user_id": 42,
        "roles": ["admin", "editor"],
        "active": True,
    }
    signed_cookie = serializer.dumps(payload)

    with app.test_request_context(
        "/",
        headers={
            "Cookie": f"session=ignored; account_session={signed_cookie}"
        },
    ):
        opened = interface.open_session(app, request)

    assert isinstance(opened, SecureCookieSession)
    assert dict(opened) == payload
    assert opened.modified is False


def test_open_session_rejects_a_tampered_signature():
    app = _make_app()
    interface = SecureCookieSessionInterface()
    serializer = interface.get_signing_serializer(app)
    assert serializer is not None

    signed_cookie = serializer.dumps({"user_id": 42})
    body, separator, signature = signed_cookie.rpartition(".")
    assert separator == "."
    assert signature

    replacement = "A" if signature[0] != "A" else "B"
    tampered_cookie = f"{body}{separator}{replacement}{signature[1:]}"

    opened = _open_cookie_session(app, interface, tampered_cookie)

    assert isinstance(opened, SecureCookieSession)
    assert dict(opened) == {}
    assert opened.modified is False


def test_open_session_treats_an_expired_signature_as_empty():
    app = _make_app()
    interface = SecureCookieSessionInterface()
    serializer = interface.get_signing_serializer(app)
    assert serializer is not None

    signed_cookie = serializer.dumps({"_permanent": True, "user": "alice"})

    # This produces max_age=-1, deterministically expiring even a fresh token.
    app.permanent_session_lifetime = timedelta(seconds=-1)
    opened = _open_cookie_session(app, interface, signed_cookie)

    assert isinstance(opened, SecureCookieSession)
    assert dict(opened) == {}


def test_signing_serializer_accepts_fallbacks_but_signs_with_current_key():
    interface = SecureCookieSessionInterface()
    old_app = _make_app("old-secret")
    rotated_app = _make_app("new-secret")
    rotated_app.config["SECRET_KEY_FALLBACKS"] = ["old-secret"]

    old_serializer = interface.get_signing_serializer(old_app)
    rotated_serializer = interface.get_signing_serializer(rotated_app)
    assert old_serializer is not None
    assert rotated_serializer is not None

    legacy_cookie = old_serializer.dumps({"user": "legacy"})
    legacy_session = _open_cookie_session(
        rotated_app, interface, legacy_cookie
    )
    assert isinstance(legacy_session, SecureCookieSession)
    assert dict(legacy_session) == {"user": "legacy"}

    current_cookie = rotated_serializer.dumps({"user": "current"})
    current_session = _open_cookie_session(
        rotated_app, interface, current_cookie
    )
    assert isinstance(current_session, SecureCookieSession)
    assert dict(current_session) == {"user": "current"}

    rejected_by_old_app = _open_cookie_session(
        old_app, interface, current_cookie
    )
    assert isinstance(rejected_by_old_app, SecureCookieSession)
    assert dict(rejected_by_old_app) == {}


def test_in_process_client_round_trip_uses_the_signed_session_cookie():
    app = _make_app("client-secret")

    @app.post("/login")
    def login():
        session["user_id"] = 7
        return {"logged_in": True}

    @app.get("/current-user")
    def current_user():
        return {"user_id": session.get("user_id")}

    client = app.test_client()
    response = client.post("/login")

    assert response.status_code == 200
    assert response.get_json() == {"logged_in": True}

    cookie_name = app.config["SESSION_COOKIE_NAME"]
    cookie = client.get_cookie(cookie_name)
    assert cookie is not None
    assert cookie.value

    assert client.get("/current-user").get_json() == {"user_id": 7}

    client.set_cookie(cookie_name, cookie.value + "corrupted")
    assert client.get("/current-user").get_json() == {"user_id": None}
