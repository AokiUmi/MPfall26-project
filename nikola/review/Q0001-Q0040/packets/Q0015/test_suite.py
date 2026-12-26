import pytest

from requests.exceptions import InvalidURL, MissingSchema
from requests.models import PreparedRequest, Request
from requests.utils import requote_uri


@pytest.fixture
def prepared_request():
    return PreparedRequest()


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://example.com", "http://example.com/"),
        (
            "https://example.com?download=1",
            "https://example.com/?download=1",
        ),
        (
            "  https://user:pass@example.com:8443/a b",
            "https://user:pass@example.com:8443/a%20b",
        ),
        (
            b"  https://example.com/caf\xc3\xa9",
            "https://example.com/caf%C3%A9",
        ),
    ],
)
def test_prepare_url_normalizes_urls(prepared_request, url, expected):
    assert prepared_request.prepare_url(url, None) is None
    assert prepared_request.url == expected


def test_prepare_url_accepts_stringable_objects(prepared_request):
    class StringableURL:
        def __str__(self):
            return "  http://example.com"

    prepared_request.prepare_url(StringableURL(), {"x": 1})

    assert prepared_request.url == "http://example.com/?x=1"


def test_request_prepare_merges_ordered_multivalue_params():
    params = [
        ("q", "München"),
        ("q", "köln"),
        ("tag", ["a b", "c"]),
        ("skip", None),
        ("zero", 0),
        ("enabled", False),
        ("empty", ""),
    ]

    prepared = Request(
        method="GET",
        url="https://example.com/search?existing=1#result",
        params=params,
    ).prepare()

    assert prepared.url == (
        "https://example.com/search?existing=1"
        "&q=M%C3%BCnchen&q=k%C3%B6ln"
        "&tag=a+b&tag=c&zero=0&enabled=False&empty=#result"
    )


@pytest.mark.parametrize("params", ["raw=a%20b&x=1", b"raw=a%20b&x=1"])
def test_prepare_url_accepts_preencoded_string_params(prepared_request, params):
    prepared_request.prepare_url("https://example.com/path", params)

    assert prepared_request.url == "https://example.com/path?raw=a%20b&x=1"


@pytest.mark.parametrize("params", [None, "", b"", {}, []])
def test_prepare_url_ignores_empty_params(prepared_request, params):
    prepared_request.prepare_url("https://example.com", params)

    assert prepared_request.url == "https://example.com/"


def test_prepare_url_idna_encodes_host_and_requotes_unicode(prepared_request):
    assert (
        prepared_request._get_idna_encoded_host("bücher.example")
        == "xn--bcher-kva.example"
    )

    prepared_request.prepare_url(
        "https://bücher.example/straße?town=Zürich",
        [("q", "Grüße")],
    )

    assert prepared_request.url == (
        "https://xn--bcher-kva.example/stra%C3%9Fe"
        "?town=Z%C3%BCrich&q=Gr%C3%BC%C3%9Fe"
    )


@pytest.mark.parametrize(
    ("url", "error", "message"),
    [
        (
            "example.com/path",
            MissingSchema,
            "Invalid URL 'example.com/path': No scheme supplied. "
            "Perhaps you meant https://example.com/path?",
        ),
        (
            "http://",
            InvalidURL,
            "Invalid URL 'http://': No host supplied",
        ),
        (
            "http://*.example.com",
            InvalidURL,
            "URL has an invalid label.",
        ),
        (
            "http://.example.com",
            InvalidURL,
            "URL has an invalid label.",
        ),
    ],
)
def test_prepare_url_rejects_invalid_urls(
    prepared_request, url, error, message
):
    with pytest.raises(error) as exc_info:
        prepared_request.prepare_url(url, None)

    assert str(exc_info.value) == message
    assert prepared_request.url is None


def test_prepare_url_wraps_location_parse_errors(prepared_request):
    url = "http://[::1"

    with pytest.raises(InvalidURL) as exc_info:
        prepared_request.prepare_url(url, None)

    assert url in str(exc_info.value)
    assert prepared_request.url is None


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("mailto:user@example.com", "mailto:user@example.com"),
        ("data:text/plain,hello world", "data:text/plain,hello world"),
        ("  custom+scheme:ü?x=1", "custom+scheme:ü?x=1"),
    ],
)
def test_prepare_url_leaves_non_http_urls_untouched(
    prepared_request, url, expected
):
    assert prepared_request.prepare_url(url, {"ignored": "value"}) is None
    assert prepared_request.url == expected


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        (
            "http://example.com/%7Ealice/%41%2F?q=a%20b",
            "http://example.com/~alice/A%2F?q=a%20b",
        ),
        (
            "http://example.com/a b/100%",
            "http://example.com/a%20b/100%25",
        ),
    ],
)
def test_requote_uri_handles_unreserved_and_invalid_escapes(uri, expected):
    assert requote_uri(uri) == expected
