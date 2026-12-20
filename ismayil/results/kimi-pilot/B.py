import os
from collections import OrderedDict

import pytest

import requests.utils as requests_utils
from requests.sessions import Session, merge_setting


ENV_HTTP = "http://env-http.invalid:8080"
ENV_HTTPS = "http://env-https.invalid:8443"
ENV_ALL = "http://env-all.invalid:9000"
SESSION_HTTP = "http://session-http.invalid:8081"
SESSION_HTTPS = "http://session-https.invalid:8444"
SESSION_FTP = "http://session-ftp.invalid:2121"
EXPLICIT_HTTP = "http://explicit-http.invalid:8082"


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch):
    for name in list(os.environ):
        if name.lower().endswith("_proxy") or name.upper() in {
            "REQUESTS_CA_BUNDLE",
            "CURL_CA_BUNDLE",
            "REQUEST_METHOD",
        }:
            monkeypatch.delenv(name, raising=False)

    # Retain the real environment-only proxy implementations while excluding
    # host-specific registry or system proxy configuration.
    monkeypatch.setattr(
        requests_utils, "getproxies", requests_utils.getproxies_environment
    )
    monkeypatch.setattr(
        requests_utils, "proxy_bypass", requests_utils.proxy_bypass_environment
    )


@pytest.fixture
def session():
    value = Session()
    yield value
    value.close()


@pytest.mark.parametrize(
    ("request_setting", "session_setting", "expected"),
    [
        (None, None, None),
        ("request", None, "request"),
        (None, "session", "session"),
        (False, True, False),
        ("request", "session", "request"),
        ("request", {"session": 1}, "request"),
        ({"request": 1}, "not-a-mapping", {"request": 1}),
    ],
)
def test_merge_setting_none_and_nonmapping_precedence(
    request_setting, session_setting, expected
):
    assert merge_setting(request_setting, session_setting) == expected


def test_merge_setting_merges_mappings_and_removes_none_values():
    request_setting = {
        "shared": "request",
        "request_only": 2,
        "remove_session": None,
        "remove_both": None,
    }
    session_setting = {
        "shared": "session",
        "session_only": 1,
        "remove_session": "session",
        "session_none": None,
        "remove_both": None,
    }
    request_before = request_setting.copy()
    session_before = session_setting.copy()

    merged = merge_setting(request_setting, session_setting)

    assert isinstance(merged, OrderedDict)
    assert merged == {
        "shared": "request",
        "request_only": 2,
        "session_only": 1,
    }
    assert request_setting == request_before
    assert session_setting == session_before


def test_merge_environment_settings_uses_new_session_defaults(session):
    result = session.merge_environment_settings(
        "http://service.example.com/", {}, None, None, None
    )

    assert result == {
        "proxies": {},
        "stream": False,
        "verify": True,
        "cert": None,
    }


def test_proxy_precedence_is_explicit_then_environment_then_session(
    session, monkeypatch
):
    monkeypatch.setenv("http_proxy", ENV_HTTP)
    monkeypatch.setenv("https_proxy", ENV_HTTPS)
    monkeypatch.setenv("all_proxy", ENV_ALL)
    session.proxies = {
        "http": SESSION_HTTP,
        "https": SESSION_HTTPS,
        "ftp": SESSION_FTP,
    }

    result = session.merge_environment_settings(
        "http://service.example.com/",
        {"http": EXPLICIT_HTTP},
        None,
        None,
        None,
    )

    assert dict(result["proxies"]) == {
        "http": EXPLICIT_HTTP,
        "https": ENV_HTTPS,
        "all": ENV_ALL,
        "ftp": SESSION_FTP,
    }
    assert session.proxies == {
        "http": SESSION_HTTP,
        "https": SESSION_HTTPS,
        "ftp": SESSION_FTP,
    }


def test_trust_env_false_ignores_environment_and_honors_request_overrides(
    session, monkeypatch
):
    monkeypatch.setenv("http_proxy", ENV_HTTP)
    monkeypatch.setenv("https_proxy", ENV_HTTPS)
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/environment-ca.pem")
    session.trust_env = False
    session.proxies = {"http": SESSION_HTTP, "ftp": SESSION_FTP}
    session.stream = True
    session.verify = "/session-ca.pem"
    session.cert = ("/session-cert.pem", "/session-key.pem")

    defaults = session.merge_environment_settings(
        "http://service.example.com/",
        {"http": EXPLICIT_HTTP},
        None,
        None,
        None,
    )

    assert dict(defaults["proxies"]) == {
        "http": EXPLICIT_HTTP,
        "ftp": SESSION_FTP,
    }
    assert defaults["stream"] is True
    assert defaults["verify"] == "/session-ca.pem"
    assert defaults["cert"] == ("/session-cert.pem", "/session-key.pem")

    overrides = session.merge_environment_settings(
        "http://service.example.com/", {}, False, False, "/request-cert.pem"
    )

    assert dict(overrides["proxies"]) == {
        "http": SESSION_HTTP,
        "ftp": SESSION_FTP,
    }
    assert overrides["stream"] is False
    assert overrides["verify"] is False
    assert overrides["cert"] == "/request-cert.pem"


@pytest.mark.parametrize(
    (
        "verify",
        "requests_bundle",
        "curl_bundle",
        "session_verify",
        "expected",
    ),
    [
        (
            None,
            "/requests-ca.pem",
            "/curl-ca.pem",
            "/session-ca.pem",
            "/requests-ca.pem",
        ),
        (
            True,
            None,
            "/curl-ca.pem",
            "/session-ca.pem",
            "/curl-ca.pem",
        ),
        (
            None,
            "",
            "/curl-ca.pem",
            "/session-ca.pem",
            "/curl-ca.pem",
        ),
        (None, None, None, "/session-ca.pem", "/session-ca.pem"),
        (True, None, None, "/session-ca.pem", True),
        (None, "/requests-ca.pem", None, False, "/requests-ca.pem"),
        (
            "/explicit-ca.pem",
            "/requests-ca.pem",
            "/curl-ca.pem",
            "/session-ca.pem",
            "/explicit-ca.pem",
        ),
        (
            False,
            "/requests-ca.pem",
            "/curl-ca.pem",
            "/session-ca.pem",
            False,
        ),
    ],
)
def test_ca_bundle_and_verify_precedence(
    session,
    monkeypatch,
    verify,
    requests_bundle,
    curl_bundle,
    session_verify,
    expected,
):
    if requests_bundle is not None:
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", requests_bundle)
    if curl_bundle is not None:
        monkeypatch.setenv("CURL_CA_BUNDLE", curl_bundle)
    session.verify = session_verify

    result = session.merge_environment_settings(
        "https://service.example.com/", {}, None, verify, None
    )

    if isinstance(expected, bool):
        assert result["verify"] is expected
    else:
        assert result["verify"] == expected


@pytest.mark.parametrize(
    ("no_proxy", "environment_proxies_expected"),
    [
        ("example.com", False),
        ("service.example.com:8080", False),
        ("unrelated.invalid", True),
    ],
)
def test_explicit_no_proxy_controls_environment_proxy_merge(
    session, monkeypatch, no_proxy, environment_proxies_expected
):
    monkeypatch.setenv("http_proxy", ENV_HTTP)
    monkeypatch.setenv("https_proxy", ENV_HTTPS)

    result = session.merge_environment_settings(
        "http://service.example.com:8080/resource",
        {"no_proxy": no_proxy},
        None,
        None,
        None,
    )

    expected = {"no_proxy": no_proxy}
    if environment_proxies_expected:
        expected.update({"http": ENV_HTTP, "https": ENV_HTTPS})
    assert dict(result["proxies"]) == expected


def test_no_proxy_environment_variable_bypasses_environment_proxies(
    session, monkeypatch
):
    monkeypatch.setenv("http_proxy", ENV_HTTP)
    monkeypatch.setenv("https_proxy", ENV_HTTPS)
    monkeypatch.setenv("no_proxy", "example.com")

    result = session.merge_environment_settings(
        "http://service.example.com/", {}, None, None, None
    )

    assert result["proxies"] == {}


def test_explicit_none_proxy_removes_environment_and_session_values(
    session, monkeypatch
):
    monkeypatch.setenv("http_proxy", ENV_HTTP)
    session.proxies = {"http": SESSION_HTTP}

    result = session.merge_environment_settings(
        "http://service.example.com/", {"http": None}, None, None, None
    )

    assert result["proxies"] == {}
