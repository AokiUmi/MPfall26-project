import pytest

from requests import Request
from requests.exceptions import InvalidURL, MissingSchema
from requests.models import PreparedRequest


@pytest.fixture
def prepared_request():
    return PreparedRequest()


def test_request_prepare_workflow_encodes_duplicate_unicode_params():
    prepared = Request(
        "GET",
        "https://example.com/search",
        params=[("q", "café"), ("q", "茶")],
    ).prepare()

    assert prepared.url == (
        "https://example.com/search?q=caf%C3%A9&q=%E8%8C%B6"
    )


def test_unicode_url_and_params_are_idna_encoded_and_requoted(prepared_request):
    prepared_request.prepare_url(
        "  https://bücher.example/Bücher?existing=1#über",
        [("q", "Räume & mehr")],
    )

    assert prepared_request.url == (
        "https://xn--bcher-kva.example/B%C3%BCcher"
        "?existing=1&q=R%C3%A4ume+%26+mehr#%C3%BCber"
    )


def test_structured_params_preserve_order_and_expand_values(prepared_request):
    prepared_request.prepare_url(
        "https://example.com/search",
        [
            ("q", "two words"),
            ("tag", ["python", "requests"]),
            ("skip", None),
            ("zero", 0),
            ("empty", ""),
            ("clé", "☃"),
        ],
    )

    assert prepared_request.url == (
        "https://example.com/search"
        "?q=two+words&tag=python&tag=requests&zero=0&empty="
        "&cl%C3%A9=%E2%98%83"
    )


@pytest.mark.parametrize("params", ["q=two words&empty=", b"q=two words&empty="])
def test_string_params_are_not_form_encoded(prepared_request, params):
    prepared_request.prepare_url("https://example.com/search", params)

    assert prepared_request.url == (
        "https://example.com/search?q=two%20words&empty="
    )


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (b"  https://example.com", "https://example.com/"),
        ("https://example.com/a b", "https://example.com/a%20b"),
        ("https://example.com/%7Ealice", "https://example.com/~alice"),
        (
            "https://user:pass@example.com:8443",
            "https://user:pass@example.com:8443/",
        ),
    ],
)
def test_url_normalization_and_netloc_reconstruction(
    prepared_request, url, expected
):
    prepared_request.prepare_url(url, None)

    assert prepared_request.url == expected


def test_url_objects_are_accepted_through_string_conversion(prepared_request):
    class URLObject:
        def __str__(self):
            return "https://example.com/from-object"

    prepared_request.prepare_url(URLObject(), None)

    assert prepared_request.url == "https://example.com/from-object"


def test_missing_scheme_reports_the_original_url(prepared_request):
    with pytest.raises(MissingSchema) as exc_info:
        prepared_request.prepare_url("example.com/path", {"q": "value"})

    assert str(exc_info.value) == (
        "Invalid URL 'example.com/path': No scheme supplied. "
        "Perhaps you meant https://example.com/path?"
    )
    assert prepared_request.url is None


def test_missing_host_is_rejected(prepared_request):
    with pytest.raises(InvalidURL) as exc_info:
        prepared_request.prepare_url("http://", None)

    assert str(exc_info.value) == "Invalid URL 'http://': No host supplied"
    assert prepared_request.url is None


@pytest.mark.parametrize("url", ["http://*.example.com", "http://.example.com"])
def test_invalid_ascii_host_labels_are_rejected(prepared_request, url):
    with pytest.raises(InvalidURL, match="URL has an invalid label"):
        prepared_request.prepare_url(url, None)


def test_url_parser_location_errors_become_invalid_url(prepared_request):
    with pytest.raises(InvalidURL):
        prepared_request.prepare_url("http://[::1", None)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("mailto:user@example.com", "mailto:user@example.com"),
        ("DATA:text/plain,hello world", "DATA:text/plain,hello world"),
        (
            "  data:text/plain,café 100%",
            "data:text/plain,café 100%",
        ),
    ],
)
def test_non_http_urls_bypass_preparation_and_ignore_params(
    prepared_request, url, expected
):
    prepared_request.prepare_url(url, {"ignored": "a value"})

    assert prepared_request.url == expected


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("bücher.example", "xn--bcher-kva.example"),
        ("☃.net", "xn--n3h.net"),
    ],
)
def test_real_idna_host_encoding_helper(host, expected):
    assert PreparedRequest._get_idna_encoded_host(host) == expected
