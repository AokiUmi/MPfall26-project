import io

import pytest
import requests
from requests.exceptions import TooManyRedirects
from requests.models import Response
from requests.structures import CaseInsensitiveDict


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    for name in (
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
        "NETRC",
    ):
        monkeypatch.delenv(name, raising=False)


def make_response(request, status, headers, body):
    response = Response()
    response.status_code = status
    response.headers = CaseInsensitiveDict(headers)
    response.url = request.url
    response.request = request
    response.raw = io.BytesIO(body)
    response._content = body
    response._content_consumed = True
    return response


class ScriptedTransport:
    def __init__(self):
        self.routes = {}
        self.requests = []
        self.bodies = []
        self.options = []

    def add(self, url, status=200, location=None, headers=None, body=b"ok"):
        response_headers = dict(headers or {})
        if location is not None:
            response_headers["Location"] = location
        self.routes.setdefault(url, []).append(
            (status, response_headers, body)
        )

    def send(self, request, **kwargs):
        self.requests.append(request)
        self.options.append(kwargs.copy())

        body = request.body
        if hasattr(body, "read"):
            body = body.read()
        self.bodies.append(body)

        pending = self.routes.get(request.url)
        if not pending:
            raise AssertionError(f"Unexpected transport request: {request.url}")
        status, headers, body = pending.pop(0)
        return make_response(request, status, headers, body)

    @property
    def urls(self):
        return [request.url for request in self.requests]


@pytest.fixture
def transport(monkeypatch):
    script = ScriptedTransport()

    def fake_send(adapter, request, **kwargs):
        return script.send(request, **kwargs)

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", fake_send)
    return script


@pytest.fixture
def session():
    with requests.Session() as session:
        session.trust_env = False
        yield session


@pytest.mark.parametrize(
    ("status", "initial_method", "expected_method", "expected_body"),
    [
        (301, "POST", "GET", None),
        (302, "POST", "GET", None),
        (303, "POST", "GET", None),
        (307, "POST", "POST", b"payload"),
        (308, "POST", "POST", b"payload"),
        (301, "PUT", "PUT", None),
        (303, "HEAD", "HEAD", None),
    ],
)
def test_redirect_rebuilds_method_body_and_headers(
    session,
    transport,
    status,
    initial_method,
    expected_method,
    expected_body,
):
    start = "http://example.test/start"
    destination = "http://example.test/destination"
    transport.add(start, status=status, location=destination)
    transport.add(destination, body=b"complete")

    response = session.request(
        initial_method,
        start,
        data=b"payload",
        headers={
            "Content-Type": "application/octet-stream",
            "Transfer-Encoding": "chunked",
            "X-Trace": "preserved",
        },
    )

    assert transport.urls == [start, destination]
    assert transport.requests[0].body == b"payload"
    redirected = transport.requests[1]
    assert redirected.method == expected_method
    assert redirected.body == expected_body
    assert transport.bodies == [b"payload", expected_body]
    assert redirected.headers["X-Trace"] == "preserved"

    if expected_body is None:
        for header in ("Content-Length", "Content-Type", "Transfer-Encoding"):
            assert header not in redirected.headers
    else:
        assert redirected.headers["Content-Length"] == "7"
        assert redirected.headers["Content-Type"] == "application/octet-stream"
        assert redirected.headers["Transfer-Encoding"] == "chunked"

    assert response.url == destination
    assert response.request is redirected
    assert response.request.method == expected_method
    assert response.content == b"complete"
    assert [item.status_code for item in response.history] == [status]
    assert response.history[0].url == start


def test_temporary_redirect_rewinds_seekable_request_body(session, transport):
    start = "http://example.test/upload"
    destination = "http://example.test/replayed"
    transport.add(start, status=307, location=destination)
    transport.add(destination, body=b"rewound")

    response = session.post(start, data=io.BytesIO(b"payload"))

    assert transport.urls == [start, destination]
    assert transport.bodies == [b"payload", b"payload"]
    assert [request.method for request in transport.requests] == ["POST", "POST"]
    assert transport.requests[1].headers["Content-Length"] == "7"
    assert response.content == b"rewound"
    assert [item.status_code for item in response.history] == [307]


def test_relative_scheme_relative_utf8_locations_and_fragments(
    session, transport
):
    start = "http://example.test/start#old"
    first = "http://example.test/first%20path?x=1#old"
    second = "http://example.test/caf%C3%A9#new"
    final = "http://example.test/final#new"
    utf8_location = b"//example.test/caf\xc3\xa9#new".decode("latin1")

    transport.add(start, status=302, location="/first path?x=1")
    transport.add(first, status=302, location=utf8_location)
    transport.add(second, status=302, location="final")
    transport.add(final, body=b"arrived")

    response = session.get(start)

    assert transport.urls == [start, first, second, final]
    assert response.url == final
    assert response.content == b"arrived"
    assert [item.url for item in response.history] == [start, first, second]
    assert response.history[0].history == []
    assert [item.url for item in response.history[1].history] == [start]
    assert [item.url for item in response.history[2].history] == [start, first]


def test_authorization_is_retained_for_tls_upgrade_and_stripped_cross_host(
    session, transport
):
    start = "http://example.test/start"
    secure = "https://example.test/secure"
    final = "http://other.test/final"
    transport.add(start, status=302, location=secure)
    transport.add(secure, status=302, location=final)
    transport.add(final)

    response = session.get(start, headers={"Authorization": "Bearer token"})

    assert transport.urls == [start, secure, final]
    assert [
        request.headers.get("Authorization") for request in transport.requests
    ] == ["Bearer token", "Bearer token", None]
    assert [item.status_code for item in response.history] == [302, 302]


def test_redirect_regenerates_cookie_header_for_each_destination(
    session, transport
):
    start = "http://example.test/start"
    same_host = "http://example.test/next"
    other_host = "http://other.test/final"
    transport.add(start, status=302, location=same_host)
    transport.add(same_host, status=302, location=other_host)
    transport.add(other_host)
    session.cookies.set("token", "abc", domain="example.test", path="/")

    response = session.get(start)

    assert transport.urls == [start, same_host, other_host]
    assert [
        request.headers.get("Cookie") for request in transport.requests
    ] == ["token=abc", "token=abc", None]
    assert [item.status_code for item in response.history] == [302, 302]


@pytest.mark.parametrize(
    ("old_url", "new_url", "expected"),
    [
        ("http://example.test/a", "http://example.test:80/b", False),
        ("https://example.test/a", "https://example.test:444/b", True),
        ("http://example.test/a", "https://example.test:443/b", False),
        ("http://example.test:8080/a", "https://example.test/b", True),
        ("https://example.test/a", "http://example.test/b", True),
        ("http://example.test/a", "http://other.test/b", True),
    ],
)
def test_should_strip_auth_scheme_host_and_port_rules(
    session, old_url, new_url, expected
):
    assert session.should_strip_auth(old_url, new_url) is expected


@pytest.mark.parametrize(
    ("scheme", "expected_header"),
    [
        ("http", "Basic dXNlcjpwYXNz"),
        ("https", None),
    ],
)
def test_redirect_rebuilds_proxy_authorization(
    session, transport, scheme, expected_header
):
    start = f"{scheme}://example.test/start"
    destination = f"{scheme}://example.test/next"
    proxy = "http://user:pass@proxy.test:8080"
    transport.add(start, status=302, location="/next")
    transport.add(destination)

    session.get(
        start,
        headers={"Proxy-Authorization": "Basic stale"},
        proxies={scheme: proxy},
    )

    assert transport.requests[0].headers["Proxy-Authorization"] == "Basic stale"
    redirected = transport.requests[1]
    if expected_header is None:
        assert "Proxy-Authorization" not in redirected.headers
    else:
        assert redirected.headers["Proxy-Authorization"] == expected_header
    assert transport.options[1]["proxies"][scheme] == proxy


@pytest.mark.parametrize(("limit", "expected_calls"), [(0, 1), (2, 3)])
def test_redirect_limit_stops_at_the_exceeded_response(
    session, transport, limit, expected_calls
):
    urls = [f"http://example.test/{index}" for index in range(4)]
    for index in range(3):
        transport.add(urls[index], status=302, location=urls[index + 1])
    session.max_redirects = limit

    with pytest.raises(TooManyRedirects) as caught:
        session.get(urls[0])

    assert str(caught.value) == f"Exceeded {limit} redirects."
    assert transport.urls == urls[:expected_calls]
    response = caught.value.response
    assert response.url == urls[expected_calls - 1]
    assert response.status_code == 302
    assert [item.url for item in response.history] == urls[: expected_calls - 1]


@pytest.mark.parametrize(
    ("status", "headers"),
    [
        (302, {}),
        (302, {"Location": ""}),
        (200, {"Location": "http://example.test/unused"}),
    ],
)
def test_response_without_usable_redirect_target_is_final(
    session, transport, status, headers
):
    url = "http://example.test/no-redirect"
    transport.add(url, status=status, headers=headers, body=b"not redirected")

    response = session.get(url)

    assert response.status_code == status
    assert response.url == url
    assert response.content == b"not redirected"
    assert response.history == []
    assert transport.urls == [url]
