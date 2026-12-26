import io
from email import policy
from email.parser import BytesParser

import pytest
from requests.exceptions import InvalidJSONError
from requests.models import PreparedRequest, Request
from requests.structures import CaseInsensitiveDict


@pytest.fixture
def prepared_request():
    def make_request(method="POST", headers=None):
        request = PreparedRequest()
        request.method = method
        request.headers = CaseInsensitiveDict(headers or {})
        return request

    return make_request


def parse_multipart(body, content_type):
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: "
        + content_type.encode("ascii")
        + b"\r\nMIME-Version: 1.0\r\n\r\n"
        + body
    )
    assert message.is_multipart()
    return message


def test_form_data_preparation_through_request_workflow():
    data = [
        ("a", "1"),
        ("a", "2"),
        ("empty", ""),
        ("none", None),
        ("multi", ["x", "y"]),
        ("number", 7),
        ("snowman", "☃"),
    ]
    request = Request(
        method="POST", url="http://example.test/submit", data=data
    ).prepare()

    expected = (
        "a=1&a=2&empty=&multi=x&multi=y&number=7"
        "&snowman=%E2%98%83"
    )
    assert request.body == expected
    assert request.headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert request.headers["Content-Length"] == str(len(expected.encode("ascii")))


@pytest.mark.parametrize("raw", ["raw-body", b"\x00raw-body\xff"])
def test_raw_string_and_bytes_bodies_are_not_form_encoded(prepared_request, raw):
    request = prepared_request(headers={"Content-Length": "999"})

    request.prepare_body(raw, None)

    assert request.body == raw
    assert request.headers["Content-Length"] == str(len(raw))
    assert "Content-Type" not in request.headers


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            {"message": "hello", "items": [1, True]},
            b'{"message": "hello", "items": [1, true]}',
        ),
        ([], b"[]"),
        (False, b"false"),
        (0, b"0"),
        ("snowman ☃", b'"snowman \\u2603"'),
    ],
)
def test_json_bodies_are_utf8_bytes_with_headers(
    prepared_request, payload, expected
):
    request = prepared_request()

    request.prepare_body(data={}, files=None, json=payload)

    assert request.body == expected
    assert request.headers["Content-Type"] == "application/json"
    assert request.headers["Content-Length"] == str(len(expected))


@pytest.mark.parametrize(
    "payload",
    [float("nan"), float("inf"), {"nested": float("-inf")}],
)
def test_non_finite_json_raises_invalid_json_error(prepared_request, payload):
    request = prepared_request()

    with pytest.raises(InvalidJSONError) as caught:
        request.prepare_body(data=None, files=None, json=payload)

    assert caught.value.request is request
    assert request.body is None
    assert len(request.headers) == 0


def test_truthy_form_data_takes_precedence_over_json(prepared_request):
    request = prepared_request()

    request.prepare_body(
        data=[("form", "yes")], files=None, json={"ignored": True}
    )

    assert request.body == "form=yes"
    assert request.headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert request.headers["Content-Length"] == "8"


@pytest.mark.parametrize(
    ("data", "json_value", "expected_body"),
    [
        ({"a": "b"}, None, "a=b"),
        (None, {"a": "b"}, b'{"a": "b"}'),
    ],
)
def test_explicit_content_type_is_not_replaced(
    prepared_request, data, json_value, expected_body
):
    request = prepared_request(headers={"content-type": "application/custom"})

    request.prepare_body(data=data, files=None, json=json_value)

    assert request.body == expected_body
    assert request.headers["Content-Type"] == "application/custom"


@pytest.mark.parametrize(
    ("method", "expected_length"),
    [("GET", None), ("HEAD", None), ("POST", "0"), ("DELETE", "0")],
)
def test_absent_body_content_length_depends_on_method(
    prepared_request, method, expected_length
):
    request = prepared_request(method=method)

    request.prepare_body(None, None)

    assert request.body is None
    assert request.headers.get("Content-Length") == expected_length
    assert "Content-Type" not in request.headers


def test_absent_body_preserves_explicit_content_length(prepared_request):
    request = prepared_request(headers={"Content-Length": "17"})

    request.prepare_body(None, None)

    assert request.headers["Content-Length"] == "17"


def test_seekable_file_stream_uses_remaining_length_and_records_position(
    prepared_request, tmp_path
):
    request = prepared_request()
    path = tmp_path / "request-body.bin"
    path.write_bytes(b"abcdef")

    with path.open("rb") as stream:
        stream.seek(2)
        request.prepare_body(stream, None)

        assert request.body is stream
        assert request._body_position == 2
        assert request.headers["Content-Length"] == "4"
        assert "Transfer-Encoding" not in request.headers
        assert "Content-Type" not in request.headers
        assert stream.tell() == 2
        assert request.body.read() == b"cdef"


def test_unknown_length_iterator_is_chunked_without_being_consumed(
    prepared_request,
):
    request = prepared_request()

    def chunks():
        yield b"ab"
        yield b"cd"

    stream = chunks()
    request.prepare_body(stream, None)

    assert request.body is stream
    assert request._body_position is None
    assert request.headers["Transfer-Encoding"] == "chunked"
    assert "Content-Length" not in request.headers
    assert b"".join(request.body) == b"abcd"


def test_zero_length_stream_uses_chunked_encoding(prepared_request):
    request = prepared_request()
    stream = io.BytesIO(b"")

    request.prepare_body(stream, None)

    assert request.body is stream
    assert request._body_position == 0
    assert request.headers["Transfer-Encoding"] == "chunked"
    assert "Content-Length" not in request.headers


def test_unsupported_stream_position_still_produces_a_chunked_body(
    prepared_request,
):
    class UnsupportedPositionStream:
        def __iter__(self):
            return iter([b"chunk"])

        def tell(self):
            raise io.UnsupportedOperation("position unavailable")

    request = prepared_request()
    stream = UnsupportedPositionStream()

    request.prepare_body(stream, None)

    assert request.body is stream
    assert request._body_position is not None
    assert request.headers["Transfer-Encoding"] == "chunked"
    assert "Content-Length" not in request.headers
    assert list(request.body) == [b"chunk"]


def test_streams_and_files_are_mutually_exclusive(prepared_request):
    request = prepared_request()

    with pytest.raises(
        NotImplementedError,
        match="Streamed bodies and files are mutually exclusive",
    ):
        request.prepare_body(
            io.BytesIO(b"stream"),
            {"upload": ("a.txt", b"a")},
        )

    assert request.body is None
    assert len(request.headers) == 0


def test_multipart_fields_file_tuples_and_custom_part_headers(prepared_request):
    request = prepared_request()
    upload = io.BytesIO(b"hello world")
    data = [
        ("tag", ["one", "two"]),
        ("skip", None),
        ("count", 3),
        ("raw", b"bytes"),
    ]
    files = [
        ("pair", ("pair.txt", b"pair body")),
        ("typed", ("typed.txt", b"typed body", "text/x-typed")),
        (
            "upload",
            (
                "hello.txt",
                upload,
                "text/plain",
                {"X-Part-ID": "42"},
            ),
        ),
        ("blob", b"\x00\x01"),
        ("ignored", ("unused.txt", None)),
    ]

    request.prepare_body(data, files)

    assert isinstance(request.body, bytes)
    content_type = request.headers["Content-Type"]
    assert content_type.startswith("multipart/form-data; boundary=")
    assert request.headers["Content-Length"] == str(len(request.body))

    message = parse_multipart(request.body, content_type)
    boundary = message.get_boundary().encode("ascii")
    assert request.body.startswith(b"--" + boundary + b"\r\n")
    assert request.body.endswith(b"--" + boundary + b"--\r\n")

    parts = list(message.iter_parts())
    assert [
        part.get_param("name", header="content-disposition") for part in parts
    ] == ["tag", "tag", "count", "raw", "pair", "typed", "upload", "blob"]
    assert [part.get_filename() for part in parts] == [
        None,
        None,
        None,
        None,
        "pair.txt",
        "typed.txt",
        "hello.txt",
        "blob",
    ]
    assert [part.get_payload(decode=True) for part in parts] == [
        b"one",
        b"two",
        b"3",
        b"bytes",
        b"pair body",
        b"typed body",
        b"hello world",
        b"\x00\x01",
    ]
    assert "Content-Type" not in parts[4]
    assert parts[5].get_content_type() == "text/x-typed"
    assert parts[6].get_content_type() == "text/plain"
    assert parts[6]["X-Part-ID"] == "42"
    assert "Content-Type" not in parts[7]


@pytest.mark.parametrize("data", ["text", b"bytes", "", b""])
def test_multipart_rejects_string_data(prepared_request, data):
    request = prepared_request()

    with pytest.raises(ValueError, match="Data must not be a string"):
        request.prepare_body(data, {"upload": ("a.txt", b"a")})

    assert request.body is None
    assert len(request.headers) == 0


@pytest.mark.parametrize("files", [None, {}, []])
def test_encode_files_requires_nonempty_files(files):
    with pytest.raises(ValueError, match="Files must be provided"):
        PreparedRequest._encode_files(files, {})


@pytest.mark.parametrize(
    ("body", "expected_length"),
    [
        (b"", None),
        ("", None),
        (b"abc", "3"),
        ("☃", "1"),
        ("☃".encode("utf-8"), "3"),
    ],
)
def test_prepare_content_length_handles_empty_and_sized_bodies(
    prepared_request, body, expected_length
):
    request = prepared_request()

    request.prepare_content_length(body)

    assert request.headers.get("Content-Length") == expected_length
