import pytest

from requests.exceptions import InvalidHeader
from requests.models import PreparedRequest, Request
from requests.structures import CaseInsensitiveDict
from requests.utils import check_header_validity


def test_prepare_headers_accepts_str_and_bytes_and_preserves_values():
    prepared = PreparedRequest()

    result = prepared.prepare_headers(
        {
            "Content-Type": "text/plain",
            b"X-Binary": b"\xff\x80",
            "X-Unicode": "caf\u00e9",
            "X-Padded": "value with spaces  \t",
            "X-Empty-Text": "",
            b"X-Empty-Bytes": b"",
        }
    )

    assert result is None
    assert isinstance(prepared.headers, CaseInsensitiveDict)
    assert prepared.headers["content-type"] == "text/plain"
    assert prepared.headers["CONTENT-TYPE"] == "text/plain"
    assert "x-binary" in prepared.headers
    assert prepared.headers["X-BINARY"] == b"\xff\x80"
    assert prepared.headers["x-unicode"] == "caf\u00e9"
    assert prepared.headers["X-PADDED"] == "value with spaces  \t"
    assert prepared.headers["x-empty-text"] == ""
    assert prepared.headers["X-EMPTY-BYTES"] == b""
    assert all(isinstance(name, str) for name in prepared.headers)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("X Bad", "value"),
        ("X\tBad", "value"),
        ("X@Bad", "value"),
        ("X-\u00e9", "value"),
        ("X-Good", "bad\x00value"),
        ("X-Good", b"bad\x00value"),
    ],
    ids=[
        "space-after-first-name-character",
        "tab-after-first-name-character",
        "at-sign-in-name",
        "unicode-name",
        "nul-in-text-value",
        "nul-in-byte-value",
    ],
)
def test_prepare_headers_accepts_edge_cases_permitted_by_validation(name, value):
    prepared = PreparedRequest()

    prepared.prepare_headers({name: value})

    assert prepared.headers[name] == value
    assert list(prepared.headers.items()) == [(name, value)]


def test_prepare_headers_merges_names_differing_only_by_case():
    prepared = PreparedRequest()

    prepared.prepare_headers(
        {
            b"X-Token": "first",
            "x-token": b"second",
            "X-TOKEN": "third",
        }
    )

    assert len(prepared.headers) == 1
    assert prepared.headers["x-ToKeN"] == "third"
    assert list(prepared.headers.items()) == [("X-TOKEN", "third")]


@pytest.mark.parametrize("headers", [None, {}], ids=["none", "empty-mapping"])
def test_prepare_headers_replaces_existing_headers_even_when_input_is_empty(headers):
    prepared = PreparedRequest()
    prepared.prepare_headers({"X-Old": "stale"})
    previous_headers = prepared.headers

    prepared.prepare_headers(headers)

    assert isinstance(prepared.headers, CaseInsensitiveDict)
    assert prepared.headers is not previous_headers
    assert len(prepared.headers) == 0
    assert "x-old" not in prepared.headers


@pytest.mark.parametrize(
    ("name", "value", "invalid_part"),
    [
        (" X-Bad", "value", "name"),
        ("\tX-Bad", "value", "name"),
        ("X:Bad", "value", "name"),
        ("X-Bad:", "value", "name"),
        ("X\r\nInjected", "value", "name"),
        ("X\nInjected", "value", "name"),
        ("X\rInjected", "value", "name"),
        ("", "value", "name"),
        (b" X-Bad", b"value", "name"),
        (b"X:Bad", b"value", "name"),
        (b"X\r\nInjected", b"value", "name"),
        ("X-Good", " leading", "value"),
        ("X-Good", "\tleading", "value"),
        ("X-Good", "bad\r\nInjected: yes", "value"),
        ("X-Good", "bad\nvalue", "value"),
        ("X-Good", "bad\rvalue", "value"),
        ("X-Good", b" leading", "value"),
        ("X-Good", b"bad\r\nInjected: yes", "value"),
    ],
)
def test_prepare_headers_rejects_invalid_names_and_values(name, value, invalid_part):
    prepared = PreparedRequest()

    with pytest.raises(InvalidHeader) as exc_info:
        prepared.prepare_headers({name: value})

    assert f"header {invalid_part}" in str(exc_info.value)
    assert isinstance(prepared.headers, CaseInsensitiveDict)
    assert len(prepared.headers) == 0


@pytest.mark.parametrize(
    "headers",
    [
        {7: "value"},
        {"X-Test": 7},
        {"X-Test": None},
        {"X-Test": bytearray(b"value")},
    ],
    ids=["integer-name", "integer-value", "none-value", "bytearray-value"],
)
def test_prepare_headers_rejects_unsupported_part_types(headers):
    with pytest.raises(InvalidHeader, match="must be of type str or bytes"):
        PreparedRequest().prepare_headers(headers)


def test_non_ascii_bytes_name_passes_validation_but_cannot_be_decoded_as_ascii():
    name = b"X-\xff"
    assert check_header_validity((name, "value")) is None
    prepared = PreparedRequest()

    with pytest.raises(UnicodeDecodeError):
        prepared.prepare_headers({name: "value"})

    assert len(prepared.headers) == 0


def test_check_header_validity_validates_name_before_value():
    assert check_header_validity((b"X-Valid", b"\xffvalue")) is None
    assert check_header_validity(("X-Valid", "text with spaces  \t")) is None

    with pytest.raises(InvalidHeader) as name_error:
        check_header_validity(("bad:name", "bad\nvalue"))
    assert "header name" in str(name_error.value)

    with pytest.raises(InvalidHeader) as value_error:
        check_header_validity(("X-Valid", " leading whitespace"))
    assert "header value" in str(value_error.value)


def test_request_prepare_workflow_uses_header_preparation_without_network():
    request = Request(
        method="POST",
        url="http://example.test/resource",
        headers={b"X-Request-ID": b"abc123", "Accept": "application/json"},
        data=b"payload",
    )

    prepared = request.prepare()

    assert isinstance(prepared, PreparedRequest)
    assert isinstance(prepared.headers, CaseInsensitiveDict)
    assert prepared.method == "POST"
    assert prepared.url == "http://example.test/resource"
    assert prepared.body == b"payload"
    assert prepared.headers["x-request-id"] == b"abc123"
    assert prepared.headers["ACCEPT"] == "application/json"
    assert prepared.headers["content-length"] == "7"
