import base64

import pytest
from requests import Request, Response, Session
from requests.adapters import BaseAdapter


ORIGINAL_AUTH = "Bearer redirect-secret"


@pytest.fixture(autouse=True)
def isolate_netrc(tmp_path, monkeypatch):
    # An explicitly configured but missing file prevents fallback to the host's
    # home-directory netrc files.
    monkeypatch.setenv("NETRC", str(tmp_path / "missing.netrc"))


@pytest.fixture
def session():
    with Session() as session:
        session.trust_env = False
        yield session


@pytest.fixture
def netrc_credentials(tmp_path, monkeypatch):
    netrc_path = tmp_path / "redirect.netrc"
    netrc_path.write_text(
        "machine source.test login source-user password source-password\n"
        "machine destination.test login destination-user "
        "password destination-password\n",
        encoding="utf-8",
    )
    netrc_path.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc_path))


def basic_auth(username, password):
    encoded = base64.b64encode(
        f"{username}:{password}".encode("ascii")
    ).decode("ascii")
    return f"Basic {encoded}"


def run_rebuild(session, old_url, new_url, headers=None):
    response = Response()
    response.status_code = 302
    response.url = old_url
    response.request = Request("GET", old_url).prepare()

    redirected_request = Request("GET", new_url, headers=headers).prepare()
    session.rebuild_auth(redirected_request, response)
    return redirected_request


def check_authorization(prepared_request, expected):
    if expected is None:
        assert "Authorization" not in prepared_request.headers
    else:
        assert prepared_request.headers["Authorization"] == expected


@pytest.mark.parametrize(
    ("old_url", "new_url", "should_strip"),
    [
        pytest.param(
            "http://example.test/a",
            "http://example.test/b",
            False,
            id="same-origin",
        ),
        pytest.param(
            "http://example.test/a",
            "http://other.test/b",
            True,
            id="different-host",
        ),
        pytest.param(
            "http://EXAMPLE.test/a",
            "http://example.test/b",
            False,
            id="hostname-case-is-insensitive",
        ),
        pytest.param(
            "http://example.test/a",
            "https://example.test/b",
            False,
            id="standard-http-to-https-upgrade",
        ),
        pytest.param(
            "http://example.test:80/a",
            "https://example.test:443/b",
            False,
            id="explicit-standard-port-upgrade",
        ),
        pytest.param(
            "https://example.test/a",
            "http://example.test/b",
            True,
            id="https-to-http-downgrade",
        ),
        pytest.param(
            "http://example.test:8080/a",
            "https://example.test/b",
            True,
            id="upgrade-from-nonstandard-port",
        ),
        pytest.param(
            "http://example.test/a",
            "https://example.test:8443/b",
            True,
            id="upgrade-to-nonstandard-port",
        ),
        pytest.param(
            "http://example.test:80/a",
            "http://example.test/b",
            False,
            id="equivalent-explicit-and-default-http-ports",
        ),
        pytest.param(
            "https://example.test/a",
            "https://example.test:443/b",
            False,
            id="equivalent-explicit-and-default-https-ports",
        ),
        pytest.param(
            "http://example.test/a",
            "http://example.test:8080/b",
            True,
            id="port-change-without-scheme-change",
        ),
        pytest.param(
            "http://example.test:8080/a",
            "http://example.test:8080/b",
            False,
            id="same-nonstandard-port",
        ),
        pytest.param(
            "http://example.test:8080/a",
            "https://example.test:8080/b",
            True,
            id="scheme-change-with-same-numeric-port",
        ),
    ],
)
def test_should_strip_auth_origin_rules(
    session, old_url, new_url, should_strip
):
    assert session.should_strip_auth(old_url, new_url) is should_strip


@pytest.mark.parametrize(
    ("old_url", "new_url", "expected"),
    [
        pytest.param(
            "http://example.test/start",
            "http://example.test/next",
            ORIGINAL_AUTH,
            id="same-host-retains-auth",
        ),
        pytest.param(
            "http://example.test/start",
            "http://other.test/next",
            None,
            id="new-host-strips-auth",
        ),
        pytest.param(
            "http://example.test:80/start",
            "https://example.test/next",
            ORIGINAL_AUTH,
            id="standard-upgrade-retains-auth",
        ),
        pytest.param(
            "https://example.test/start",
            "http://example.test/next",
            None,
            id="downgrade-strips-auth",
        ),
        pytest.param(
            "http://example.test/start",
            "http://example.test:8080/next",
            None,
            id="port-change-strips-auth",
        ),
    ],
)
def test_rebuild_auth_updates_only_the_authorization_header(
    session, old_url, new_url, expected
):
    prepared = run_rebuild(
        session,
        old_url,
        new_url,
        {"authorization": ORIGINAL_AUTH, "X-Trace": "trace-value"},
    )

    check_authorization(prepared, expected)
    assert prepared.headers["X-Trace"] == "trace-value"


@pytest.mark.parametrize(
    ("old_url", "new_url", "headers"),
    [
        pytest.param(
            "http://source.test/start",
            "https://destination.test:8443/final",
            {"Authorization": ORIGINAL_AUTH},
            id="replaces-stripped-credentials",
        ),
        pytest.param(
            "http://destination.test/start",
            "https://destination.test/final",
            {},
            id="adds-credentials-without-an-original-header",
        ),
        pytest.param(
            "http://destination.test/start",
            "http://destination.test/final",
            {"Authorization": ORIGINAL_AUTH},
            id="netrc-overrides-existing-credentials",
        ),
    ],
)
def test_rebuild_auth_uses_destination_netrc_credentials(
    session, netrc_credentials, old_url, new_url, headers
):
    session.trust_env = True

    prepared = run_rebuild(session, old_url, new_url, headers)

    assert prepared.headers["Authorization"] == basic_auth(
        "destination-user", "destination-password"
    )


def test_rebuild_auth_does_not_reuse_source_netrc_credentials(
    session, netrc_credentials
):
    session.trust_env = True

    prepared = run_rebuild(
        session,
        "http://source.test/start",
        "https://unlisted.test/final",
        {"Authorization": ORIGINAL_AUTH},
    )

    check_authorization(prepared, None)


@pytest.mark.parametrize(
    ("new_url", "expected"),
    [
        pytest.param(
            "http://destination.test/final",
            None,
            id="cross-host-remains-stripped",
        ),
        pytest.param(
            "http://source.test/next",
            ORIGINAL_AUTH,
            id="same-host-header-is-not-replaced",
        ),
    ],
)
def test_rebuild_auth_ignores_netrc_when_trust_env_is_disabled(
    session, netrc_credentials, new_url, expected
):
    prepared = run_rebuild(
        session,
        "http://source.test/start",
        new_url,
        {"Authorization": ORIGINAL_AUTH},
    )

    check_authorization(prepared, expected)


class ScriptedRedirectAdapter(BaseAdapter):
    def __init__(self, *redirect_locations):
        self.redirect_locations = list(redirect_locations)
        self.requests = []

    def send(self, request, **kwargs):
        self.requests.append(request)

        response = Response()
        response.request = request
        response.url = request.url
        response._content_consumed = True

        if self.redirect_locations:
            response.status_code = 302
            response.headers["Location"] = self.redirect_locations.pop(0)
            response._content = b""
        else:
            response.status_code = 200
            response._content = b"complete"

        return response

    def close(self):
        pass


@pytest.mark.parametrize(
    ("redirect_location", "expected_auth"),
    [
        pytest.param(
            "https://origin.test/final",
            ORIGINAL_AUTH,
            id="standard-upgrade-through-real-redirect-workflow",
        ),
        pytest.param(
            "http://origin.test:8080/final",
            None,
            id="port-change-through-real-redirect-workflow",
        ),
        pytest.param(
            "http://other.test/final",
            None,
            id="host-change-through-real-redirect-workflow",
        ),
    ],
)
def test_redirect_workflow_applies_rebuild_auth_to_subsequent_request(
    session, redirect_location, expected_auth
):
    adapter = ScriptedRedirectAdapter(redirect_location)
    session.mount("http://", adapter)
    session.mount("https://", adapter)

    with session.get(
        "http://origin.test/start",
        headers={"Authorization": ORIGINAL_AUTH, "X-Trace": "trace-value"},
        allow_redirects=True,
    ) as response:
        assert response.status_code == 200
        assert response.content == b"complete"
        assert len(response.history) == 1
        assert response.history[0].status_code == 302

    assert [request.url for request in adapter.requests] == [
        "http://origin.test/start",
        redirect_location,
    ]
    initial_request, redirected_request = adapter.requests
    assert initial_request.headers["Authorization"] == ORIGINAL_AUTH
    check_authorization(redirected_request, expected_auth)
    assert redirected_request.headers["X-Trace"] == "trace-value"
    assert response.request is redirected_request
