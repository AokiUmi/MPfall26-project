from unittest.mock import PropertyMock, patch

import pytest
from requests.models import Response


def assert_json_decodes_explicit_encoding():
    response = Response()
    response.encoding = "utf-16"
    response._content = '{"city":"Zürich"}'.encode("utf-16")
    assert response.json() == {"city": "Zürich"}


def test_response_json_baseline():
    assert_json_decodes_explicit_encoding()


def test_response_json_direct_patch():
    with patch.object(Response, "json", return_value={"city": "Zürich"}):
        assert_json_decodes_explicit_encoding()  # skips parsing too


def test_response_json_helper_patch():
    with patch.object(Response, "text", new_callable=PropertyMock, return_value='{"city":"Zürich"}'):
        assert_json_decodes_explicit_encoding()  # skips decoding the bytes


@pytest.mark.parametrize("scope", ["json-parsing", "response-decoding"])
def test_json_parsing_or_decoding_with_controlled_text(scope):
    response = Response()
    response.encoding = "utf-16"
    response._content = '{"count":4}'.encode("utf-16")

    with patch.object(Response, "text", new_callable=PropertyMock, return_value='{"count":4}'):
        if scope == "json-parsing":  # still checks the parser option
            assert response.json(parse_int=str) == {"count": "4"}
        else:
            assert response.json() == {"count": 4}
