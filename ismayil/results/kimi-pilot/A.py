import os
from collections import OrderedDict

import pytest

import requests.utils as requests_utils
from requests.sessions import Session, merge_setting


@pytest.fixture(autouse=True)
def isolate_proxy_and_ca_environment(monkeypatch):
    for name in list(os.environ):
        if name.lower().endswith("_proxy"):
            monkeypatch.delenv(name, raising=False)

    for name in ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "REQUEST_METHOD"):
        monkeypatch.delenv(name, raising=False)

    # Isolate OS proxy-bypass configuration while retaining Requests' real
    # environment parsing, no_proxy handling, and proxy merging.
    monkeypatch.setattr(requests_utils, "proxy_bypass", lambda hostname: False)


@pytest.fixture
def session():
    value = Session()
    yield value
    value.close()


@pytest.mark.parametrize(
    ("request_setting", "session_setting", "expected"),
    [
        (None, None, None),
        ({"request": 1}, None, {"request": 1}),
        (None, {"session": 2}, {"session": 2}),
        (False, True, False),
        (0, 10, 0),
        ("/request-ca.pem", "/session-ca.pem", "/request-ca.pem"),
        ({"request": 1}, "not-a-mapping", {"request": 1}),
    ],
)
def test_merge_setting_none_and_non_mapping_precedence(
    request_setting, session_setting, expected
):
    assert merge_setting(request_setting, session_setting) == expected


def test_merge_setting_merges_mappings_and_removes_none_values():
    session_setting = OrderedDict(
        [
            ("session", "kept"),
            ("override", "session"),
            ("remove", "session"),
            ("session_none", None),
        ]
    )
    request_setting = OrderedDict(
        [
            ("override", "request"),
            ("request", "added"),
            ("remove", None),
            ("request_none", None),
        ]
    )
    original_session = session_setting.copy()
    original_request = request_setting.copy()

    result = merge_setting(request_setting, session_setting)

    assert isinstance(result, OrderedDict)
    assert result == OrderedDict(
        [("session", "kept"), ("override", "request"), ("request", "added")]
    )
    assert session_setting == original_session
    assert request_setting == original_request


def test_default_session_environment_settings(monkeypatch, session):
    monkeypatch.setenv("no_proxy", "example.com")

    result = session.merge_environment_settings(
        "http://example.com/resource", {}, None, None, None
    )

    assert result == {
        "proxies": {},
        "stream": False,
        "verify": True,
        "cert": None,
    }


def test_trust_env_false_ignores_environment_and_uses_session_defaults(
    monkeypatch, session
):
    monkeypatch.setenv("http_proxy", "http://environment-http.invalid:8300")
    monkeypatch.setenv("https_proxy", "http://environment-https.invalid:8301")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/environment-ca.pem")
    monkeypatch.setenv("CURL_CA_BUNDLE", "/curl-ca.pem")

    session.trust_env = False
    session.proxies = {
        "http": "http://session-http.invalid:8100",
        "https": "http://session-https.invalid:8101",
    }
    session.stream = True
    session.verify = "/session-ca.pem"
    session.cert = ("/session-cert.pem", "/session-key.pem")

    result = session.merge_environment_settings(
        "http://example.com/resource",
        {"https": "http://explicit-https.invalid:8201"},
        None,
        None,
        None,
    )

    assert result == {
        "proxies": {
            "http": "http://session-http.invalid:8100",
            "https": "http://explicit-https.invalid:8201",
        },
        "stream": True,
        "verify": "/session-ca.pem",
        "cert": ("/session-cert.pem", "/session-key.pem"),
    }


def test_explicit_environment_and_session_proxy_precedence(monkeypatch, session):
    monkeypatch.setenv("http_proxy", "http://environment-http.invalid:8300")
    monkeypatch.setenv("https_proxy", "http://environment-https.invalid:8301")
    monkeypatch.setenv("all_proxy", "http://environment-all.invalid:8302")

    session.proxies = {
        "http": "http://session-http.invalid:8100",
        "https": "http://session-https.invalid:8101",
        "all": "http://session-all.invalid:8102",
        "session_only": "http://session-only.invalid:8103",
    }
    request_proxies = {
        "http": "http://explicit-http.invalid:8200",
        "no_proxy": "unrelated.invalid",
    }

    result = session.merge_environment_settings(
        "http://example.com/resource", request_proxies, None, None, None
    )

    assert result == {
        "proxies": {
            "http": "http://explicit-http.invalid:8200",
            "https": "http://environment-https.invalid:8301",
            "all": "http://environment-all.invalid:8302",
            "session_only": "http://session-only.invalid:8103",
            "no_proxy": "unrelated.invalid",
        },
        "stream": False,
        "verify": True,
        "cert": None,
    }


@pytest.mark.parametrize("no_proxy_source", ["request", "environment"])
def test_no_proxy_bypasses_environment_without_discarding_other_settings(
    monkeypatch, session, no_proxy_source
):
    monkeypatch.setenv("http_proxy", "http://environment-http.invalid:8300")
    monkeypatch.setenv("https_proxy", "http://environment-https.invalid:8301")
    session.proxies = {
        "http": "http://session-http.invalid:8100",
        "session_only": "http://session-only.invalid:8103",
    }
    request_proxies = {"https": "http://explicit-https.invalid:8201"}

    expected = {
        "http": "http://session-http.invalid:8100",
        "https": "http://explicit-https.invalid:8201",
        "session_only": "http://session-only.invalid:8103",
    }
    if no_proxy_source == "request":
        request_proxies["no_proxy"] = "example.com"
        expected["no_proxy"] = "example.com"
    else:
        monkeypatch.setenv("no_proxy", "example.com")

    result = session.merge_environment_settings(
        "http://example.com/resource", request_proxies, None, None, None
    )

    assert result["proxies"] == expected


def test_explicit_none_proxy_blocks_environment_and_removes_session_value(
    monkeypatch, session
):
    monkeypatch.setenv("http_proxy", "http://environment-http.invalid:8300")
    session.proxies = {
        "http": "http://session-http.invalid:8100",
        "https": "http://session-https.invalid:8101",
    }

    result = session.merge_environment_settings(
        "http://example.com/resource",
        {"http": None, "no_proxy": "unrelated.invalid"},
        None,
        None,
        None,
    )

    assert result["proxies"] == {
        "https": "http://session-https.invalid:8101",
        "no_proxy": "unrelated.invalid",
    }


@pytest.mark.parametrize(
    ("ca_environment", "request_verify", "session_verify", "expected"),
    [
        (
            {
                "REQUESTS_CA_BUNDLE": "/requests-ca.pem",
                "CURL_CA_BUNDLE": "/curl-ca.pem",
            },
            None,
            "/session-ca.pem",
            "/requests-ca.pem",
        ),
        (
            {"CURL_CA_BUNDLE": "/curl-ca.pem"},
            True,
            "/session-ca.pem",
            "/curl-ca.pem",
        ),
        (
            {"REQUESTS_CA_BUNDLE": "", "CURL_CA_BUNDLE": "/curl-ca.pem"},
            None,
            True,
            "/curl-ca.pem",
        ),
        (
            {"CURL_CA_BUNDLE": "/curl-ca.pem"},
            None,
            False,
            "/curl-ca.pem",
        ),
        (
            {"REQUESTS_CA_BUNDLE": "/requests-ca.pem"},
            False,
            "/session-ca.pem",
            False,
        ),
        (
            {"REQUESTS_CA_BUNDLE": "/requests-ca.pem"},
            "/explicit-ca.pem",
            "/session-ca.pem",
            "/explicit-ca.pem",
        ),
        ({}, None, "/session-ca.pem", "/session-ca.pem"),
        ({}, True, "/session-ca.pem", True),
    ],
)
def test_ca_bundle_and_verify_precedence(
    monkeypatch,
    session,
    ca_environment,
    request_verify,
    session_verify,
    expected,
):
    monkeypatch.setenv("no_proxy", "example.com")
    for name, value in ca_environment.items():
        monkeypatch.setenv(name, value)
    session.verify = session_verify

    result = session.merge_environment_settings(
        "https://example.com/resource", {}, None, request_verify, None
    )

    assert result["verify"] == expected
    assert result["proxies"] == {}
