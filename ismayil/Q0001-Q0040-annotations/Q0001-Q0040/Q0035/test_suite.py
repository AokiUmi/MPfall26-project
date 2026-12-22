import os

import pytest
import requests
from requests import utils
from requests.compat import getproxies_environment, proxy_bypass_environment


ENV_HTTP = "http://env-http:8080"
ENV_HTTPS = "http://env-https:8443"
ENV_ALL = "socks5://env-all:1080"
EXPLICIT_HTTP = "http://explicit-http:3128"
EXPLICIT_HTTPS = "http://explicit-https:4443"


@pytest.fixture(autouse=True)
def isolate_proxy_environment(monkeypatch):
    for name in tuple(os.environ):
        if name.lower().endswith("_proxy") or name.upper() == "REQUEST_METHOD":
            monkeypatch.delenv(name, raising=False)

    # Isolate platform-specific proxy configuration while retaining urllib's
    # real environment parsing. The requests helpers under test remain intact.
    monkeypatch.setattr(utils, "getproxies", getproxies_environment)
    monkeypatch.setattr(utils, "proxy_bypass", proxy_bypass_environment)


def _prepared_request(url):
    return requests.Request("GET", url).prepare()


@pytest.mark.parametrize(
    ("url", "explicit", "environment", "trust_env", "expected"),
    [
        pytest.param(
            "http://example.test/",
            {},
            {"HTTP_PROXY": ENV_HTTP},
            True,
            {"http": ENV_HTTP},
            id="scheme-proxy-from-environment",
        ),
        pytest.param(
            "https://secure.example.test/resource",
            {},
            {"ALL_PROXY": ENV_ALL},
            True,
            {"https": ENV_ALL},
            id="all-proxy-fallback",
        ),
        pytest.param(
            "https://secure.example.test/",
            {},
            {"HTTPS_PROXY": ENV_HTTPS, "ALL_PROXY": ENV_ALL},
            True,
            {"https": ENV_HTTPS},
            id="scheme-proxy-precedes-all-proxy",
        ),
        pytest.param(
            "http://example.test/",
            {"http": EXPLICIT_HTTP},
            {"HTTP_PROXY": ENV_HTTP, "ALL_PROXY": ENV_ALL},
            True,
            {"http": EXPLICIT_HTTP},
            id="explicit-scheme-proxy-wins",
        ),
        pytest.param(
            "http://example.test/",
            {"http": ""},
            {"HTTP_PROXY": ENV_HTTP},
            True,
            {"http": ""},
            id="present-empty-explicit-entry-is-not-replaced",
        ),
        pytest.param(
            "http://example.test/",
            {"https": EXPLICIT_HTTPS},
            {"HTTP_PROXY": ENV_HTTP, "ALL_PROXY": ENV_ALL},
            False,
            {"https": EXPLICIT_HTTPS},
            id="trust-env-disabled",
        ),
        pytest.param(
            "http://example.test/",
            None,
            {"HTTP_PROXY": ENV_HTTP},
            True,
            {"http": ENV_HTTP},
            id="none-explicit-mapping",
        ),
        pytest.param(
            "http://example.test/",
            None,
            {"HTTP_PROXY": ENV_HTTP},
            False,
            {},
            id="none-explicit-mapping-with-trust-env-disabled",
        ),
    ],
)
def test_resolve_proxies_precedence_and_trust_env(
    monkeypatch, url, explicit, environment, trust_env, expected
):
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    original = None if explicit is None else explicit.copy()
    resolved = utils.resolve_proxies(
        _prepared_request(url), explicit, trust_env=trust_env
    )

    assert resolved == expected
    if explicit is not None:
        assert explicit == original
        assert resolved is not explicit


@pytest.mark.parametrize(
    ("url", "no_proxy"),
    [
        pytest.param(
            "http://api.example.test:8080/path",
            "example.test:8080",
            id="hostname-and-port",
        ),
        pytest.param(
            "http://10.23.4.5/",
            "10.0.0.0/8",
            id="ipv4-cidr",
        ),
        pytest.param(
            "http://192.0.2.15/",
            "192.0.2.15",
            id="exact-ipv4-address",
        ),
        pytest.param(
            "http://api.example.test/",
            " other.test , example.test , ",
            id="whitespace-and-multiple-entries",
        ),
        pytest.param(
            "http://api.example.test/",
            "*",
            id="wildcard-delegates-to-proxy-bypass",
        ),
    ],
)
def test_no_proxy_exclusions_apply_consistently(monkeypatch, url, no_proxy):
    monkeypatch.setenv("HTTP_PROXY", ENV_HTTP)
    proxies = {"no_proxy": no_proxy}

    assert utils.should_bypass_proxies(url, no_proxy=no_proxy) is True
    assert utils.get_environ_proxies(url, no_proxy=no_proxy) == {}

    resolved = utils.resolve_proxies(_prepared_request(url), proxies)
    assert resolved == {"no_proxy": no_proxy}
    assert resolved is not proxies
    assert proxies == {"no_proxy": no_proxy}


def test_explicit_no_proxy_overrides_environment_exclusion(monkeypatch):
    url = "http://api.example.test/"
    monkeypatch.setenv("HTTP_PROXY", ENV_HTTP)
    monkeypatch.setenv("no_proxy", "example.test")
    proxies = {"no_proxy": "unrelated.test"}

    assert utils.should_bypass_proxies(url, no_proxy=proxies["no_proxy"]) is False

    # urllib's complete environment mapping exposes no_proxy under "no".
    assert utils.get_environ_proxies(url, no_proxy=proxies["no_proxy"]) == {
        "http": ENV_HTTP,
        "no": "example.test",
    }

    resolved = utils.resolve_proxies(_prepared_request(url), proxies)
    assert resolved == {"no_proxy": "unrelated.test", "http": ENV_HTTP}
    assert resolved is not proxies
    assert proxies == {"no_proxy": "unrelated.test"}


def test_get_environ_proxies_returns_full_mapping_and_honors_environment_no_proxy(
    monkeypatch,
):
    url = "http://api.example.test/"
    monkeypatch.setenv("HTTP_PROXY", ENV_HTTP)
    monkeypatch.setenv("HTTPS_PROXY", ENV_HTTPS)
    monkeypatch.setenv("ALL_PROXY", ENV_ALL)

    assert utils.get_environ_proxies(url) == {
        "http": ENV_HTTP,
        "https": ENV_HTTPS,
        "all": ENV_ALL,
    }

    monkeypatch.setenv("NO_PROXY", "example.test")
    request = _prepared_request(url)
    assert utils.get_environ_proxies(url) == {}
    assert utils.resolve_proxies(request, {}) == {}

    # Bypassing environment proxies does not remove an explicitly supplied proxy.
    explicit = {"http": EXPLICIT_HTTP}
    resolved = utils.resolve_proxies(request, explicit)
    assert resolved == {"http": EXPLICIT_HTTP}
    assert resolved is not explicit
    assert explicit == {"http": EXPLICIT_HTTP}


def test_urls_without_hostnames_bypass_environment_proxies(monkeypatch):
    url = "file:///tmp/proxy-test-data"
    monkeypatch.setenv("ALL_PROXY", ENV_ALL)
    request = requests.Request("GET", url)

    assert utils.should_bypass_proxies(url, no_proxy=None) is True
    assert utils.get_environ_proxies(url) == {}
    assert utils.resolve_proxies(request, None) == {}
