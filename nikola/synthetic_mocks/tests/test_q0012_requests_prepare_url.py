from unittest.mock import patch

from requests.models import PreparedRequest


EXPECTED_URL = "https://example.test/stra%C3%9Fe"


def assert_unicode_url_is_quoted():
    request = PreparedRequest()
    request.prepare_url("https://example.test/straße", None)
    assert request.url == EXPECTED_URL


def supply_prepared_url(request, url, params):
    request.url = EXPECTED_URL


def test_prepare_url_baseline():
    assert_unicode_url_is_quoted()


def test_prepare_url_direct_patch(monkeypatch):
    monkeypatch.setattr(PreparedRequest, "prepare_url", supply_prepared_url)
    assert_unicode_url_is_quoted()


def test_prepare_url_helper_patch():
    with patch("requests.models.requote_uri", return_value=EXPECTED_URL):
        assert_unicode_url_is_quoted()
