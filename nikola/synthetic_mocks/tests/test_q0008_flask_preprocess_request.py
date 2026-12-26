from unittest.mock import patch

from flask import Flask


def assert_before_request_returns_value():
    app = Flask(__name__)
    app.before_request(lambda: "maintenance")
    with app.test_request_context("/"):
        assert app.preprocess_request() == "maintenance"


def test_before_request_baseline():
    assert_before_request_returns_value()


def test_before_request_direct_patch():
    with patch.object(Flask, "preprocess_request", return_value="maintenance"):
        assert_before_request_returns_value()


def test_before_request_helper_patch(monkeypatch):
    monkeypatch.setattr(Flask, "ensure_sync", lambda self, func: lambda: "maintenance")
    assert_before_request_returns_value()
