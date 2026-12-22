import codecs
import io
import json
from decimal import Decimal

import pytest

from requests.compat import JSONDecodeError as CompatJSONDecodeError
from requests.exceptions import InvalidJSONError
from requests.exceptions import JSONDecodeError as RequestsJSONDecodeError
from requests.models import Response
from requests.utils import guess_json_utf


@pytest.fixture
def response_factory():
    def build(content, encoding=None):
        response = Response()
        response.status_code = 200
        response.headers["Content-Type"] = "application/json"
        response.raw = io.BytesIO(content)
        response.encoding = encoding
        return response

    return build


@pytest.mark.parametrize(
    "encoding",
    [
        "utf-8",
        "utf-8-sig",
        "utf-16",
        "utf-16-le",
        "utf-16-be",
        "utf-32",
        "utf-32-le",
        "utf-32-be",
    ],
)
def test_json_decodes_detected_unicode_encodings(response_factory, encoding):
    expected = {
        "message": "héllo 世界",
        "items": [1, True, None],
    }
    document = json.dumps(expected, ensure_ascii=False, separators=(",", ":"))
    response = response_factory(document.encode(encoding))

    assert response.json() == expected


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"0", 0),
        (b"[]", []),
        (b"{}", {}),
        (b"null", None),
        (b"false", False),
        (b'"hi"', "hi"),
    ],
)
def test_json_decodes_short_and_scalar_documents(
    response_factory, content, expected
):
    result = response_factory(content).json()

    assert result == expected
    assert type(result) is type(expected)


@pytest.mark.parametrize(
    ("content", "encoding", "expected"),
    [
        (
            b'{"drink":"caf\xe9","price":"\xa35"}',
            "cp1252",
            {"drink": "café", "price": "£5"},
        ),
        (
            b'{"word":"caf\xff"}',
            "utf-8",
            {"word": "caf\ufffd"},
        ),
    ],
)
def test_json_honors_explicit_encoding_and_replaces_decode_errors(
    response_factory, content, encoding, expected
):
    response = response_factory(content, encoding=encoding)

    assert response.json() == expected


def test_json_forwards_decoder_keyword_arguments(response_factory):
    response = response_factory(b'{"price": 1.25, "count": 2}')

    result = response.json(parse_float=Decimal, parse_int=str)

    assert result == {"price": Decimal("1.25"), "count": "2"}
    assert isinstance(result["price"], Decimal)


@pytest.mark.parametrize(
    (
        "content",
        "expected_msg",
        "expected_doc",
        "expected_pos",
        "expected_lineno",
        "expected_colno",
    ),
    [
        (b"", "Expecting value", "", 0, 1, 1),
        (b"not-json", "Expecting value", "not-json", 0, 1, 1),
        (b'{"a": }', "Expecting value", '{"a": }', 6, 1, 7),
        (b"{}{}", "Extra data", "{}{}", 1, 1, 2),
        (b'{\n"a":\n}', "Expecting value", '{\n"a":\n}', 7, 3, 1),
    ],
)
def test_json_wraps_empty_and_invalid_content_errors(
    response_factory,
    content,
    expected_msg,
    expected_doc,
    expected_pos,
    expected_lineno,
    expected_colno,
):
    with pytest.raises(RequestsJSONDecodeError) as caught:
        response_factory(content).json()

    error = caught.value
    assert isinstance(error, InvalidJSONError)
    assert isinstance(error, CompatJSONDecodeError)
    assert error.msg == expected_msg
    assert error.doc == expected_doc
    assert error.pos == expected_pos
    assert error.lineno == expected_lineno
    assert error.colno == expected_colno


def test_json_decode_failure_falls_back_without_leaking_unicode_error(
    response_factory,
):
    # UTF-8 detection succeeds, but decoding the first byte fails. The text
    # fallback remains invalid JSON regardless of the detected legacy codec.
    response = response_factory(b'\xff{"ok": true}')

    with pytest.raises(RequestsJSONDecodeError) as caught:
        response.json()

    assert caught.value.msg == "Expecting value"
    assert caught.value.pos == 0
    assert isinstance(caught.value.doc, str)
    assert caught.value.doc


def test_json_uses_cached_content_after_consuming_the_raw_stream(response_factory):
    content = b'{"ok": true}'
    response = response_factory(content)

    assert response.json() == {"ok": True}
    assert response.content == content
    assert response.json() == {"ok": True}


@pytest.mark.parametrize(
    ("sample", "expected"),
    [
        (b'{"x"', "utf-8"),
        (codecs.BOM_UTF8 + b"{", "utf-8-sig"),
        (codecs.BOM_UTF16_LE + b"{\x00", "utf-16"),
        (codecs.BOM_UTF16_BE + b"\x00{", "utf-16"),
        (codecs.BOM_UTF32_LE, "utf-32"),
        (codecs.BOM_UTF32_BE, "utf-32"),
        (b'{\x00"\x00', "utf-16-le"),
        (b'\x00{\x00"', "utf-16-be"),
        (b"{\x00\x00\x00", "utf-32-le"),
        (b"\x00\x00\x00{", "utf-32-be"),
        (b'{\x00\x00"', None),
        (b'\x00{"x', None),
    ],
)
def test_guess_json_utf_detects_boms_null_patterns_and_ambiguity(sample, expected):
    assert guess_json_utf(sample) == expected
