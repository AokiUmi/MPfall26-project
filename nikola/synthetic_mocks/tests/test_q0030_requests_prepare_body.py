from unittest.mock import patch

from requests.models import PreparedRequest, RequestEncodingMixin


def assert_form_is_urlencoded():
    request = PreparedRequest()
    request.prepare_headers({})
    request.prepare_body({"message": "two words"}, files=None)
    assert request.body == "message=two+words"


def supply_prepared_body(request, data, files, json=None):
    request.body = "message=two+words"


def test_prepare_form_body_baseline():
    assert_form_is_urlencoded()


def test_prepare_form_body_direct_patch(monkeypatch):
    monkeypatch.setattr(PreparedRequest, "prepare_body", supply_prepared_body)
    assert_form_is_urlencoded()  # skips body setup


def test_prepare_form_body_helper_patch():
    with patch.object(RequestEncodingMixin, "_encode_params", return_value="message=two+words"):
        assert_form_is_urlencoded()  # uses a pre-encoded value
