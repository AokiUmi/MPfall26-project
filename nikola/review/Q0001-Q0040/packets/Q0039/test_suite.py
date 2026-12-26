import base64
import json
from collections import OrderedDict

import pytest
from requests import Request, Session
from requests.cookies import RequestsCookieJar, cookiejar_from_dict
from requests.sessions import merge_setting
from requests.structures import CaseInsensitiveDict
from requests.utils import default_headers


def session_hook(response, *args, **kwargs):
    return response


def request_hook(response, *args, **kwargs):
    return response


def auth_hook(response, *args, **kwargs):
    return response


def basic_auth_header(username, password):
    credentials = f"{username}:{password}".encode("utf-8")
    encoded = base64.b64encode(credentials).decode("ascii")
    return f"Basic {encoded}"


def cookie_pairs(header):
    return dict(part.split("=", 1) for part in header.split("; "))


@pytest.fixture
def session():
    with Session() as value:
        # Preparation must not depend on proxy, netrc, or other host settings.
        value.trust_env = False
        value.headers = {}
        yield value


def test_merge_setting_returns_uncontested_objects_unchanged():
    request_setting = object()
    session_setting = object()

    assert merge_setting(request_setting, None) is request_setting
    assert merge_setting(None, session_setting) is session_setting


@pytest.mark.parametrize(
    ("request_setting", "session_setting", "expected"),
    [
        (False, True, False),
        ("request", {"session": 1}, "request"),
        ({"request": 1}, "session", {"request": 1}),
    ],
)
def test_merge_setting_non_mapping_request_value_takes_precedence(
    request_setting, session_setting, expected
):
    assert merge_setting(request_setting, session_setting) == expected


def test_merge_setting_merges_mappings_removes_none_and_preserves_inputs():
    session_setting = OrderedDict(
        [
            ("session", 1),
            ("shared", "session"),
            ("remove", "session"),
            ("session_none", None),
        ]
    )
    request_setting = OrderedDict(
        [("shared", "request"), ("request", 2), ("remove", None)]
    )
    original_session = session_setting.copy()
    original_request = request_setting.copy()

    result = merge_setting(request_setting, session_setting)

    assert isinstance(result, OrderedDict)
    assert result == OrderedDict(
        [("session", 1), ("shared", "request"), ("request", 2)]
    )
    assert result is not session_setting
    assert result is not request_setting
    assert session_setting == original_session
    assert request_setting == original_request


def test_prepare_request_uses_session_defaults_for_an_empty_request():
    with Session() as session:
        expected_headers = default_headers()
        assert session.headers == expected_headers
        assert session.auth is None
        assert session.params == {}
        assert session.hooks == {"response": []}
        assert isinstance(session.cookies, RequestsCookieJar)
        assert len(session.cookies) == 0
        assert session.trust_env is True

        session.trust_env = False
        prepared = session.prepare_request(
            Request(method="get", url="http://example.com")
        )

    assert prepared.method == "GET"
    assert prepared.url == "http://example.com/"
    assert prepared.headers == expected_headers
    assert prepared.body is None
    assert prepared._cookies.get_dict() == {}
    assert prepared.hooks == {"response": []}


def test_prepare_request_merges_headers_and_params_with_request_precedence(session):
    session.headers = {
        "X-Session": "session",
        "X-Shared": "session",
        "X-Remove": "session",
        "X-Session-None": None,
    }
    session.params = {
        "session_only": "yes",
        "shared": "session",
        "removed": "session",
    }
    request = Request(
        method="post",
        url="  http://example.com/path?existing=1",
        headers={
            "x-shared": "request",
            "X-Request": "request",
            "x-remove": None,
            "X-Request-None": None,
        },
        params={
            "shared": "request",
            "request_only": "yes",
            "removed": None,
        },
    )

    prepared = session.prepare_request(request)

    assert prepared.method == "POST"
    assert prepared.url == (
        "http://example.com/path?existing=1&session_only=yes"
        "&shared=request&request_only=yes"
    )
    assert isinstance(prepared.headers, CaseInsensitiveDict)
    assert prepared.headers["x-session"] == "session"
    assert prepared.headers["X-SHARED"] == "request"
    assert prepared.headers["x-request"] == "request"
    assert "X-Remove" not in prepared.headers
    assert "X-Session-None" not in prepared.headers
    assert "X-Request-None" not in prepared.headers
    assert prepared.headers["Content-Length"] == "0"
    assert len(prepared.headers) == 4


@pytest.mark.parametrize("use_cookie_jar", [False, True])
def test_prepare_request_merges_session_and_request_cookies_without_mutation(
    session, use_cookie_jar
):
    session_values = {"session": "yes", "shared": "session"}
    request_values = {"shared": "request", "request": "yes"}
    session_cookies = cookiejar_from_dict(session_values)
    session.cookies = session_cookies
    request_cookies = (
        cookiejar_from_dict(request_values) if use_cookie_jar else request_values
    )

    prepared = session.prepare_request(
        Request(
            method="GET",
            url="http://example.com/cookies",
            cookies=request_cookies,
        )
    )

    expected = {"session": "yes", "shared": "request", "request": "yes"}
    assert prepared._cookies is not session_cookies
    assert prepared._cookies.get_dict() == expected
    assert cookie_pairs(prepared.headers["Cookie"]) == expected
    assert session_cookies.get_dict() == session_values
    if use_cookie_jar:
        assert request_cookies.get_dict() == request_values
    else:
        assert request_cookies == request_values


def test_explicit_cookie_header_is_not_replaced_by_merged_cookies(session):
    session.cookies = cookiejar_from_dict({"session": "yes"})

    prepared = session.prepare_request(
        Request(
            method="GET",
            url="http://example.com/",
            headers={"Cookie": "manual=1"},
            cookies={"request": "yes"},
        )
    )

    assert prepared.headers["Cookie"] == "manual=1"
    assert prepared._cookies.get_dict() == {"session": "yes", "request": "yes"}


@pytest.mark.parametrize(
    (
        "trust_env",
        "request_auth",
        "session_auth",
        "netrc_result",
        "expected_authorization",
        "expects_lookup",
    ),
    [
        pytest.param(
            True,
            None,
            None,
            ("netrc-user", "netrc-pass"),
            basic_auth_header("netrc-user", "netrc-pass"),
            True,
            id="netrc-used",
        ),
        pytest.param(
            True, None, None, None, None, True, id="netrc-has-no-entry"
        ),
        pytest.param(
            False,
            None,
            None,
            ("netrc-user", "netrc-pass"),
            None,
            False,
            id="environment-not-trusted",
        ),
        pytest.param(
            True,
            ("request-user", "request-pass"),
            ("session-user", "session-pass"),
            ("netrc-user", "netrc-pass"),
            basic_auth_header("request-user", "request-pass"),
            False,
            id="request-auth-overrides-session",
        ),
        pytest.param(
            True,
            None,
            ("session-user", "session-pass"),
            ("netrc-user", "netrc-pass"),
            basic_auth_header("session-user", "session-pass"),
            False,
            id="session-auth-suppresses-netrc",
        ),
        pytest.param(
            True,
            ("request-user", "request-pass"),
            None,
            ("netrc-user", "netrc-pass"),
            basic_auth_header("request-user", "request-pass"),
            False,
            id="request-auth-suppresses-netrc",
        ),
    ],
)
def test_prepare_request_auth_precedence_and_netrc_boundary(
    session,
    monkeypatch,
    trust_env,
    request_auth,
    session_auth,
    netrc_result,
    expected_authorization,
    expects_lookup,
):
    url = "http://example.com/private"
    lookups = []

    def fake_get_netrc_auth(requested_url):
        lookups.append(requested_url)
        return netrc_result

    monkeypatch.setattr("requests.sessions.get_netrc_auth", fake_get_netrc_auth)
    session.trust_env = trust_env
    session.auth = session_auth

    prepared = session.prepare_request(
        Request(method="GET", url=url, auth=request_auth)
    )

    assert lookups == ([url] if expects_lookup else [])
    if expected_authorization is None:
        assert "Authorization" not in prepared.headers
    else:
        assert prepared.headers["Authorization"] == expected_authorization


@pytest.mark.parametrize(
    ("netrc_result", "expected_username", "expected_password"),
    [
        pytest.param(
            ("netrc-user", "netrc-pass"),
            "netrc-user",
            "netrc-pass",
            id="netrc-precedes-url-credentials",
        ),
        pytest.param(
            None,
            "url-user",
            "url-pass",
            id="url-credentials-used-when-netrc-has-no-entry",
        ),
    ],
)
def test_prepare_request_netrc_and_url_auth_interaction(
    session,
    monkeypatch,
    netrc_result,
    expected_username,
    expected_password,
):
    url = "http://url-user:url-pass@example.com/private"
    lookups = []

    def fake_get_netrc_auth(requested_url):
        lookups.append(requested_url)
        return netrc_result

    monkeypatch.setattr("requests.sessions.get_netrc_auth", fake_get_netrc_auth)
    session.trust_env = True

    prepared = session.prepare_request(Request(method="GET", url=url))

    assert lookups == [url]
    assert prepared.headers["Authorization"] == basic_auth_header(
        expected_username, expected_password
    )


def test_prepare_request_falls_back_to_credentials_in_url(session):
    prepared = session.prepare_request(
        Request(
            method="GET",
            url="http://url-user:url-pass@example.com/private",
        )
    )

    assert prepared.headers["Authorization"] == basic_auth_header(
        "url-user", "url-pass"
    )


def test_auth_object_runs_after_body_preparation_and_before_merged_hooks(session):
    class RecordingAuth:
        def __init__(self, label, hook=None):
            self.label = label
            self.hook = hook
            self.calls = []

        def __call__(self, prepared):
            self.calls.append(
                (
                    prepared.method,
                    prepared.url,
                    prepared.body,
                    prepared.headers.get("Content-Type"),
                    prepared.headers.get("Content-Length"),
                    prepared.headers.get("X-Request"),
                )
            )
            prepared.headers["X-Auth"] = self.label
            if self.hook is not None:
                prepared.register_hook("response", self.hook)
            return prepared

    session_auth = RecordingAuth("session")
    request_auth = RecordingAuth("request", auth_hook)
    session.auth = session_auth
    session.hooks = {"response": [session_hook]}
    expected_body = b'{"value": 3}'

    prepared = session.prepare_request(
        Request(
            method="POST",
            url="http://example.com/submit",
            headers={"X-Request": "yes"},
            json={"value": 3},
            auth=request_auth,
        )
    )

    assert session_auth.calls == []
    assert request_auth.calls == [
        (
            "POST",
            "http://example.com/submit",
            expected_body,
            "application/json",
            str(len(expected_body)),
            "yes",
        )
    ]
    assert prepared.body == expected_body
    assert json.loads(prepared.body) == {"value": 3}
    assert prepared.headers["Content-Type"] == "application/json"
    assert prepared.headers["Content-Length"] == str(len(expected_body))
    assert prepared.headers["X-Auth"] == "request"
    assert prepared.hooks["response"] == [auth_hook, session_hook]


@pytest.mark.parametrize(
    ("request_hooks", "session_hooks", "expected_response_hooks"),
    [
        pytest.param(
            {"response": [request_hook]},
            {"response": []},
            [request_hook],
            id="request-only",
        ),
        pytest.param(
            None,
            {"response": [session_hook]},
            [session_hook],
            id="session-only",
        ),
        pytest.param(
            {"response": [request_hook]},
            {"response": [session_hook]},
            [request_hook],
            id="request-response-hooks-replace-session-hooks",
        ),
        pytest.param(
            {"response": []}, None, [], id="no-session-hooks"
        ),
    ],
)
def test_prepare_request_hook_precedence(
    session, request_hooks, session_hooks, expected_response_hooks
):
    session.hooks = session_hooks

    prepared = session.prepare_request(
        Request(
            method="GET",
            url="http://example.com/",
            hooks=request_hooks,
        )
    )

    assert prepared.hooks["response"] == expected_response_hooks
