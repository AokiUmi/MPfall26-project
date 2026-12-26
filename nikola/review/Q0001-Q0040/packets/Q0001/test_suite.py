import base64
import io
from email.message import Message
from types import SimpleNamespace

import pytest
from urllib3.response import HTTPResponse

from requests.adapters import HTTPAdapter
from requests.exceptions import TooManyRedirects
from requests.models import PreparedRequest, Request, Response
from requests.sessions import Session, SessionRedirectMixin


class ScriptedAdapter(HTTPAdapter):
    """Return real Response objects backed by in-memory urllib3 responses."""

    def __init__(self, script):
        super().__init__()
        self.script = list(script)
        self.requests = []
        self.send_kwargs = []
        self.responses = []

    def send(self, request, **kwargs):
        if not self.script:
            raise AssertionError(f"Unexpected request: {request.url}")

        self.requests.append(request)
        self.send_kwargs.append(kwargs.copy())
        spec = self.script.pop(0)
        raw = HTTPResponse(
            body=io.BytesIO(spec.get("body", b"")),
            headers=spec.get("headers", {}),
            status=spec["status"],
            reason="scripted",
            preload_content=False,
        )

        set_cookie = spec.get("set_cookie", ())
        if set_cookie:
            message = Message()
            for value in set_cookie:
                message.add_header("Set-Cookie", value)
            raw._original_response = SimpleNamespace(msg=message)

        response = self.build_response(request, raw)
        self.responses.append(response)
        return response


@pytest.fixture
def session_factory():
    sessions = []

    def factory(script):
        session = Session()
        session.trust_env = False
        adapter = ScriptedAdapter(script)
        session.mount("http://", adapter)
        sessions.append(session)
        return session, adapter

    yield factory
    for session in sessions:
        session.close()


@pytest.fixture
def redirect_mixin():
    return SessionRedirectMixin()


def cookie_values(header):
    return dict(item.split("=", 1) for item in header.split("; "))


def test_relative_redirect_rebuilds_request_cookies_and_history(session_factory):
    session, adapter = session_factory(
        [
            {
                "status": 302,
                "headers": {"Location": "/next path?x=1"},
                "body": b"redirect body",
                "set_cookie": ["from_redirect=yes; Path=/"],
            },
            {"status": 200, "body": b"finished"},
        ]
    )
    session.cookies.set("session", "abc", domain="example.test", path="/")
    prepared = session.prepare_request(
        Request(
            "POST",
            "http://example.test/start#kept",
            data=b"payload",
            headers={
                "Authorization": "Bearer token",
                "Content-Type": "application/octet-stream",
                "X-Trace": "retain",
            },
        )
    )
    prepared.headers["Cookie"] = "stale=only"
    prepared.headers["Transfer-Encoding"] = "chunked"

    final = session.send(prepared)

    assert len(adapter.requests) == 2
    original, redirected = adapter.requests
    assert original.method == "POST"
    assert original.body == b"payload"
    assert redirected.method == "GET"
    assert redirected.url == "http://example.test/next%20path?x=1#kept"
    assert redirected.body is None
    for header in ("Content-Length", "Content-Type", "Transfer-Encoding"):
        assert header not in redirected.headers
    assert redirected.headers["Authorization"] == "Bearer token"
    assert redirected.headers["X-Trace"] == "retain"
    assert cookie_values(redirected.headers["Cookie"]) == {
        "session": "abc",
        "from_redirect": "yes",
    }
    assert session.cookies.get("from_redirect") == "yes"

    assert final is adapter.responses[1]
    assert final.request is redirected
    assert final.status_code == 200
    assert final.content == b"finished"
    assert final.history == adapter.responses[:1]
    assert final.history[0].content == b"redirect body"
    assert final.history[0].history == []


def test_307_and_308_preserve_method_body_headers_and_nested_history(session_factory):
    session, adapter = session_factory(
        [
            {
                "status": 307,
                "headers": {"Location": "http://example.test/second"},
            },
            {"status": 308, "headers": {"Location": "/final"}},
            {"status": 200, "body": b"ok"},
        ]
    )
    prepared = session.prepare_request(
        Request(
            "POST",
            "http://example.test/upload",
            data=b"payload",
            headers={"Content-Type": "application/octet-stream"},
        )
    )

    final = session.send(prepared)

    assert [request.method for request in adapter.requests] == ["POST"] * 3
    assert [request.body for request in adapter.requests] == [b"payload"] * 3
    assert [request.url for request in adapter.requests] == [
        "http://example.test/upload",
        "http://example.test/second",
        "http://example.test/final",
    ]
    assert [request.headers["Content-Length"] for request in adapter.requests] == [
        "7",
        "7",
        "7",
    ]
    assert all(
        request.headers["Content-Type"] == "application/octet-stream"
        for request in adapter.requests
    )
    assert final.history == adapter.responses[:2]
    assert [response.status_code for response in final.history] == [307, 308]
    assert adapter.responses[0].history == []
    assert adapter.responses[1].history == adapter.responses[:1]


def test_cross_origin_redirect_strips_auth_and_rebuilds_proxy_auth(session_factory):
    session, adapter = session_factory(
        [
            {
                "status": 302,
                "headers": {"Location": "//other.test/next step"},
            },
            {"status": 200},
        ]
    )
    prepared = session.prepare_request(
        Request(
            "GET",
            "http://example.test/start",
            headers={
                "Authorization": "Bearer secret",
                "Proxy-Authorization": "Basic stale",
                "X-Trace": "retain",
            },
        )
    )
    proxy_url = "http://proxy_user:proxy_pass@proxy.test:8080"
    proxies = {"http": proxy_url, "no_proxy": ""}

    final = session.send(prepared, proxies=proxies)

    redirected = adapter.requests[1]
    assert redirected.url == "http://other.test/next%20step"
    assert "Authorization" not in redirected.headers
    expected_proxy_auth = "Basic " + base64.b64encode(
        b"proxy_user:proxy_pass"
    ).decode("ascii")
    assert redirected.headers["Proxy-Authorization"] == expected_proxy_auth
    assert redirected.headers["X-Trace"] == "retain"
    assert adapter.send_kwargs[1]["proxies"]["http"] == proxy_url
    assert final.status_code == 200


def test_redirect_limit_stops_transport_and_exposes_response_history(session_factory):
    session, adapter = session_factory(
        [
            {"status": 302, "headers": {"Location": "/one"}},
            {"status": 302, "headers": {"Location": "/two"}},
            {"status": 200},
        ]
    )
    session.max_redirects = 1
    prepared = session.prepare_request(
        Request("GET", "http://example.test/start")
    )

    with pytest.raises(TooManyRedirects) as exc_info:
        session.send(prepared)

    assert str(exc_info.value) == "Exceeded 1 redirects."
    assert len(adapter.requests) == 2
    assert [request.url for request in adapter.requests] == [
        "http://example.test/start",
        "http://example.test/one",
    ]
    failure_response = exc_info.value.response
    assert failure_response is adapter.responses[1]
    assert failure_response.url == "http://example.test/one"
    assert failure_response.headers["Location"] == "/two"
    assert failure_response.history == adapter.responses[:1]


def test_get_redirect_target_decodes_utf8_and_rejects_non_redirects(redirect_mixin):
    response = Response()
    response.status_code = 302
    response.headers["Location"] = "/caf\u00c3\u00a9"
    assert redirect_mixin.get_redirect_target(response) == "/caf\u00e9"

    response.status_code = 200
    assert redirect_mixin.get_redirect_target(response) is None

    response.status_code = 302
    response.headers.clear()
    assert redirect_mixin.get_redirect_target(response) is None


@pytest.mark.parametrize(
    ("status_code", "original_method", "expected_method"),
    [
        (301, "POST", "GET"),
        (301, "PUT", "PUT"),
        (302, "POST", "GET"),
        (302, "HEAD", "HEAD"),
        (303, "POST", "GET"),
        (303, "HEAD", "HEAD"),
        (307, "POST", "POST"),
        (308, "POST", "POST"),
    ],
)
def test_rebuild_method_semantics(
    redirect_mixin, status_code, original_method, expected_method
):
    request = PreparedRequest()
    request.method = original_method
    response = Response()
    response.status_code = status_code

    redirect_mixin.rebuild_method(request, response)

    assert request.method == expected_method


@pytest.mark.parametrize(
    ("old_url", "new_url", "expected"),
    [
        ("http://example.test/a", "http://other.test/b", True),
        ("http://example.test/a", "http://example.test:80/b", False),
        ("https://example.test:443/a", "https://example.test/b", False),
        ("http://example.test/a", "https://example.test/b", False),
        ("https://example.test/a", "http://example.test/b", True),
        ("http://example.test/a", "http://example.test:8080/b", True),
        (
            "http://example.test:8080/a",
            "http://example.test:8080/b",
            False,
        ),
        ("http://example.test:8080/a", "https://example.test/b", True),
    ],
)
def test_should_strip_auth_origin_rules(
    redirect_mixin, old_url, new_url, expected
):
    assert redirect_mixin.should_strip_auth(old_url, new_url) is expected
