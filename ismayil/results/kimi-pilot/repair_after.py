import os

import pytest

from requests.sessions import Session, merge_setting
from requests.utils import get_environ_proxies


URL = "http://example.test/resource"


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    for name in list(os.environ):
        if (
            name.lower().endswith("_proxy")
            or name.upper()
            in {"REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "REQUEST_METHOD"}
        ):
            monkeypatch.delenv(name, raising=False)


@pytest.fixture
def session():
    with Session() as session:
        yield session


@pytest.mark.parametrize(
    ("request_value", "session_value", "expected"),
    [
        ("request", None, "request"),
        (None, "session", "session"),
        (False, True, False),
        (
            {"request": 2, "discard": None},
            {"session": 1, "request": 1, "discard": 3},
            {"session": 1, "request": 2},
        ),
    ],
)
def test_merge_setting_precedence(request_value, session_value, expected):
    assert merge_setting(request_value, session_value) == expected


def test_explicit_environment_and_session_proxy_precedence(session, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://env-http.test:8080")
    monkeypatch.setenv("https_proxy", "http://env-https.test:8443")
    session.proxies = {
        "http": "http://session-http.test:3128",
        "all": "http://session-all.test:9000",
    }
    request_proxies = {"http": "http://explicit-http.test:8081"}

    result = session.merge_environment_settings(
        URL, request_proxies, None, None, None
    )

    assert result == {
        "proxies": {
            "http": "http://explicit-http.test:8081",
            "all": "http://session-all.test:9000",
            "https": "http://env-https.test:8443",
        },
        "stream": False,
        "verify": True,
        "cert": None,
    }
    assert request_proxies == {
        "http": "http://explicit-http.test:8081",
        "https": "http://env-https.test:8443",
    }


def test_trust_env_false_ignores_environment_and_uses_session_defaults(
    session, monkeypatch
):
    monkeypatch.setenv("http_proxy", "http://env-http.test:8080")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/environment/ca.pem")
    session.trust_env = False
    session.proxies = {"https": "http://session-proxy.test:8443"}
    session.stream = True
    session.verify = "/session/ca.pem"
    session.cert = ("session.crt", "session.key")

    result = session.merge_environment_settings(URL, {}, None, None, None)

    assert result == {
        "proxies": {"https": "http://session-proxy.test:8443"},
        "stream": True,
        "verify": "/session/ca.pem",
        "cert": ("session.crt", "session.key"),
    }


@pytest.mark.parametrize(
    ("request_verify", "requests_bundle", "curl_bundle", "expected"),
    [
        (None, "/requests/ca.pem", "/curl/ca.pem", "/requests/ca.pem"),
        (True, None, "/curl/ca.pem", "/curl/ca.pem"),
        (True, "", "/curl/ca.pem", "/curl/ca.pem"),
        (False, "/requests/ca.pem", "/curl/ca.pem", False),
        (
            "/explicit/ca.pem",
            "/requests/ca.pem",
            "/curl/ca.pem",
            "/explicit/ca.pem",
        ),
    ],
)
def test_verify_environment_and_explicit_precedence(
    session, monkeypatch, request_verify, requests_bundle, curl_bundle, expected
):
    monkeypatch.setenv("no_proxy", "example.test")
    if requests_bundle is not None:
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", requests_bundle)
    if curl_bundle is not None:
        monkeypatch.setenv("CURL_CA_BUNDLE", curl_bundle)
    session.verify = "/session/ca.pem"

    result = session.merge_environment_settings(
        URL, {}, None, request_verify, None
    )

    assert result["verify"] == expected


def test_explicit_no_proxy_bypasses_environment_before_session_merge(
    session, monkeypatch
):
    monkeypatch.setenv("http_proxy", "http://env-http.test:8080")
    monkeypatch.setenv("no_proxy", "unrelated.invalid")

    assert get_environ_proxies(URL, no_proxy="example.test") == {}

    result = session.merge_environment_settings(
        URL, {"no_proxy": "example.test"}, None, None, None
    )

    assert result["proxies"] == {"no_proxy": "example.test"}


def test_explicit_scalar_settings_override_session_defaults(session):
    session.trust_env = False
    session.stream = True
    session.verify = False
    session.cert = ("session.crt", "session.key")

    result = session.merge_environment_settings(
        URL, {}, False, True, ("explicit.crt", "explicit.key")
    )

    assert result["stream"] is False
    assert result["verify"] is True
    assert result["cert"] == ("explicit.crt", "explicit.key")
