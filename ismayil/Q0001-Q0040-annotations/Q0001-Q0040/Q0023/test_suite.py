import base64
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from requests.cookies import RequestsCookieJar, cookiejar_from_dict, create_cookie
from requests.models import PreparedRequest, Request
from requests.sessions import Session, merge_setting


URL = "https://example.test/resource"


@pytest.fixture
def session():
    session = Session()
    # Prevent host netrc configuration from affecting tests that do not
    # explicitly exercise environment authentication.
    session.trust_env = False
    try:
        yield session
    finally:
        session.close()


def basic_auth(credentials):
    username, password = credentials
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode(
        "ascii"
    )
    return f"Basic {token}"


def cookie_header(prepared):
    header = prepared.headers.get("Cookie", "")
    return dict(
        piece.strip().split("=", 1) for piece in header.split(";") if piece.strip()
    )


def test_session_defaults_and_mutable_state_are_independent():
    with Session() as first, Session() as second:
        assert first.headers["User-Agent"] == f"python-requests/{requests.__version__}"
        assert first.headers["Accept"] == "*/*"
        assert first.headers["Connection"] == "keep-alive"
        assert first.auth is None
        assert first.proxies == {}
        assert first.params == {}
        assert first.stream is False
        assert first.verify is True
        assert first.cert is None
        assert first.max_redirects == 30
        assert first.trust_env is True
        assert first.hooks == {"response": []}
        assert isinstance(first.cookies, RequestsCookieJar)
        assert len(first.cookies) == 0

        first.headers["X-Test"] = "first"
        first.cookies.set("session", "first")
        first.hooks["response"].append(lambda response: response)

        assert "X-Test" not in second.headers
        assert len(second.cookies) == 0
        assert second.hooks == {"response": []}


@pytest.mark.parametrize(
    ("request_setting", "session_setting", "expected"),
    [
        pytest.param(
            {"request": 1}, None, {"request": 1}, id="session-none"
        ),
        pytest.param(
            None, {"session": 1}, {"session": 1}, id="request-none"
        ),
        pytest.param(False, {"session": 1}, False, id="scalar-request-wins"),
        pytest.param(
            "request", {"session": 1}, "request", id="non-mapping-request-wins"
        ),
        pytest.param(
            {"shared": "request", "remove": None},
            {
                "session": "yes",
                "shared": "session",
                "remove": "session",
                "unused": None,
            },
            {"session": "yes", "shared": "request"},
            id="mapping-merge-and-none-removal",
        ),
    ],
)
def test_merge_setting_precedence(request_setting, session_setting, expected):
    assert merge_setting(request_setting, session_setting) == expected


def test_prepare_request_merges_headers_and_params_case_insensitively(session):
    session.headers.update(
        {
            "X-Shared": "session",
            "X-Session": "session-only",
            "X-Remove": "session",
        }
    )
    session.params = {
        "session": "s",
        "shared": "session",
        "remove": "session",
    }
    request = Request(
        "post",
        "https://example.test/root?existing=1",
        headers={
            "x-shared": "request",
            "X-Request": "request-only",
            "X-Remove": None,
            "user-agent": None,
        },
        params={
            "shared": "request",
            "multi": ["a", "b"],
            "remove": None,
        },
    )

    prepared = session.prepare_request(request)

    assert isinstance(prepared, PreparedRequest)
    assert prepared.method == "POST"
    assert prepared.headers["X-Shared"] == "request"
    assert prepared.headers["X-Session"] == "session-only"
    assert prepared.headers["X-Request"] == "request-only"
    assert prepared.headers["Accept"] == "*/*"
    assert "X-Remove" not in prepared.headers
    assert "User-Agent" not in prepared.headers
    assert prepared.body is None
    assert prepared.headers["Content-Length"] == "0"
    assert parse_qs(urlsplit(prepared.url).query) == {
        "existing": ["1"],
        "session": ["s"],
        "shared": ["request"],
        "multi": ["a", "b"],
    }

    # Merging must not consume or modify the reusable session settings.
    assert session.params["remove"] == "session"
    assert session.params["shared"] == "session"


def test_prepare_request_merges_cookies_and_enforces_cookie_scope(session):
    session.cookies = cookiejar_from_dict(
        {"session": "s", "shared": "session"}
    )
    session.cookies.set_cookie(
        create_cookie(
            "scoped", "yes", domain="example.test", path="/private"
        )
    )
    session.cookies.set_cookie(
        create_cookie(
            "secure-only",
            "yes",
            domain="example.test",
            path="/",
            secure=True,
        )
    )
    session.cookies.set_cookie(
        create_cookie(
            "elsewhere", "no", domain="other.test", path="/"
        )
    )

    secure_prepared = session.prepare_request(
        Request(
            "GET",
            "https://example.test/private/item",
            cookies={"request": "r", "shared": "request"},
        )
    )

    assert cookie_header(secure_prepared) == {
        "session": "s",
        "shared": "request",
        "request": "r",
        "scoped": "yes",
        "secure-only": "yes",
    }

    public_prepared = session.prepare_request(
        Request("GET", "http://example.test/public")
    )
    assert cookie_header(public_prepared) == {
        "session": "s",
        # The earlier request-specific override did not mutate the session jar.
        "shared": "session",
    }


def test_explicit_cookie_header_is_not_regenerated_from_jar(session):
    session.cookies.set("from-session", "value")

    prepared = session.prepare_request(
        Request(
            "GET",
            URL,
            headers={"Cookie": "manual=1"},
            cookies={"from-request": "value"},
        )
    )

    assert prepared.headers["Cookie"] == "manual=1"
    assert prepared._cookies.get("from-request") == "value"


@pytest.mark.parametrize(
    (
        "request_auth",
        "session_auth",
        "trust_env",
        "netrc_result",
        "expected_auth",
        "expect_netrc_call",
    ),
    [
        pytest.param(
            ("request", "pw"),
            ("session", "pw"),
            True,
            ("netrc", "pw"),
            ("request", "pw"),
            False,
            id="request-over-session-and-netrc",
        ),
        pytest.param(
            None,
            ("session", "pw"),
            True,
            ("netrc", "pw"),
            ("session", "pw"),
            False,
            id="session-over-netrc",
        ),
        pytest.param(
            None,
            None,
            True,
            ("netrc", "pw"),
            ("netrc", "pw"),
            True,
            id="netrc-fallback",
        ),
        pytest.param(
            None, None, True, None, None, True, id="netrc-miss"
        ),
        pytest.param(
            None,
            None,
            False,
            ("netrc", "pw"),
            None,
            False,
            id="trust-env-disabled",
        ),
    ],
)
def test_auth_precedence_and_netrc_lookup(
    session,
    monkeypatch,
    request_auth,
    session_auth,
    trust_env,
    netrc_result,
    expected_auth,
    expect_netrc_call,
):
    calls = []

    def fake_get_netrc_auth(url):
        calls.append(url)
        return netrc_result

    monkeypatch.setattr(
        "requests.sessions.get_netrc_auth", fake_get_netrc_auth
    )
    session.auth = session_auth
    session.trust_env = trust_env

    prepared = session.prepare_request(
        Request("GET", URL, auth=request_auth)
    )

    assert calls == ([URL] if expect_netrc_call else [])
    if expected_auth is None:
        assert "Authorization" not in prepared.headers
    else:
        assert prepared.headers["Authorization"] == basic_auth(expected_auth)


def test_url_credentials_are_used_after_netrc_only_without_explicit_auth(
    session, monkeypatch
):
    url = "https://url-user:url-pass@example.test/resource"
    calls = []

    def fake_get_netrc_auth(request_url):
        calls.append(request_url)
        return None

    monkeypatch.setattr(
        "requests.sessions.get_netrc_auth", fake_get_netrc_auth
    )
    session.trust_env = True

    from_url = session.prepare_request(Request("GET", url))
    assert from_url.headers["Authorization"] == basic_auth(
        ("url-user", "url-pass")
    )
    assert calls == [url]

    explicit = session.prepare_request(
        Request("GET", url, auth=("explicit", "pw"))
    )
    assert explicit.headers["Authorization"] == basic_auth(("explicit", "pw"))
    assert calls == [url]


@pytest.mark.parametrize(
    ("use_session_hook", "use_request_hook", "expected_tail"),
    [
        pytest.param(False, False, [], id="no-registered-hooks"),
        pytest.param(True, False, ["session"], id="session-hook-inherited"),
        pytest.param(False, True, ["request"], id="request-hook"),
        pytest.param(
            True,
            True,
            ["request"],
            id="request-response-hooks-replace-session-list",
        ),
    ],
)
def test_auth_observes_prepared_body_and_runs_before_merged_hooks(
    session, use_session_hook, use_request_hook, expected_tail
):
    events = []

    def auth_hook(response, *args, **kwargs):
        events.append("auth")
        return response

    def session_hook(response, *args, **kwargs):
        events.append("session")
        return response

    def request_hook(response, *args, **kwargs):
        events.append("request")
        return response

    class RecordingAuth:
        def __init__(self):
            self.snapshot = None

        def __call__(self, prepared):
            self.snapshot = (
                prepared.method,
                prepared.body,
                prepared.headers.get("Content-Type"),
                prepared.headers.get("Cookie"),
                list(prepared.hooks["response"]),
            )
            prepared.headers["X-Auth"] = "applied"
            prepared.register_hook("response", auth_hook)
            return prepared

    auth = RecordingAuth()
    session.hooks = {
        "response": [session_hook] if use_session_hook else []
    }
    request_hooks = (
        {"response": [request_hook]} if use_request_hook else None
    )

    prepared = session.prepare_request(
        Request(
            "post",
            URL,
            json={"value": 1},
            cookies={"c": "v"},
            auth=auth,
            hooks=request_hooks,
        )
    )

    assert auth.snapshot == (
        "POST",
        b'{"value": 1}',
        "application/json",
        "c=v",
        [],
    )
    assert prepared.headers["X-Auth"] == "applied"
    assert prepared.headers["Content-Length"] == str(len(prepared.body))

    hooks = {
        "auth": auth_hook,
        "session": session_hook,
        "request": request_hook,
    }
    assert prepared.hooks["response"] == [
        hooks[name] for name in ["auth", *expected_tail]
    ]
    # Preparation registers response callbacks; it does not dispatch them.
    assert events == []


@pytest.mark.parametrize(
    ("data", "json_value", "expected_body", "expected_content_type"),
    [
        pytest.param(
            {"a": ["1", "2"], "space": "hello world"},
            None,
            "a=1&a=2&space=hello+world",
            "application/x-www-form-urlencoded",
            id="form-mapping",
        ),
        pytest.param(
            "raw-body", None, "raw-body", None, id="raw-string"
        ),
        pytest.param(
            None,
            {"ok": True},
            b'{"ok": true}',
            "application/json",
            id="json",
        ),
    ],
)
def test_prepare_request_encodes_body_and_content_headers(
    session, data, json_value, expected_body, expected_content_type
):
    prepared = session.prepare_request(
        Request("POST", URL, data=data, json=json_value)
    )

    assert prepared.body == expected_body
    body_size = (
        len(expected_body.encode("utf-8"))
        if isinstance(expected_body, str)
        else len(expected_body)
    )
    assert prepared.headers["Content-Length"] == str(body_size)
    if expected_content_type is None:
        assert "Content-Type" not in prepared.headers
    else:
        assert prepared.headers["Content-Type"] == expected_content_type


def test_prepare_request_builds_multipart_body_from_real_file(
    session, tmp_path
):
    upload = tmp_path / "upload.txt"
    upload.write_bytes(b"file-contents")

    with upload.open("rb") as stream:
        prepared = session.prepare_request(
            Request(
                "POST",
                "https://example.test/upload",
                data={"field": "value"},
                files={"file": (upload.name, stream, "text/plain")},
            )
        )

    assert isinstance(prepared.body, bytes)
    assert prepared.headers["Content-Type"].startswith(
        "multipart/form-data; boundary="
    )
    assert prepared.headers["Content-Length"] == str(len(prepared.body))
    assert b'name="field"' in prepared.body
    assert b"\r\n\r\nvalue\r\n" in prepared.body
    assert b'name="file"; filename="upload.txt"' in prepared.body
    assert b"Content-Type: text/plain" in prepared.body
    assert b"file-contents" in prepared.body
