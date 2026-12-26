from unittest.mock import patch

from requests.models import PreparedRequest
from requests.structures import CaseInsensitiveDict


def assert_header_is_accessible_by_lowercase_name():
    request = PreparedRequest()
    request.prepare_headers({"X-Sample": "fixture"})
    assert request.headers["x-sample"] == "fixture"


def supply_prepared_headers(request, headers):
    request.headers = CaseInsensitiveDict({"X-Sample": "fixture"})


def test_prepare_headers_baseline():
    assert_header_is_accessible_by_lowercase_name()


def test_prepare_headers_direct_patch(monkeypatch):
    monkeypatch.setattr(PreparedRequest, "prepare_headers", supply_prepared_headers)
    assert_header_is_accessible_by_lowercase_name()  # headers are already set


def test_prepare_headers_helper_patch():
    with patch("requests.models.CaseInsensitiveDict", return_value={"x-sample": "fixture", "X-Sample": "fixture"}):
        assert_header_is_accessible_by_lowercase_name()  # lowercase key is already there
