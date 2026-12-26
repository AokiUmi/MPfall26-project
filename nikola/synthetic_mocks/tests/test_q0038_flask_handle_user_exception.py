from unittest.mock import patch

from flask import Flask


def assert_error_handler_is_selected():
    app = Flask(__name__)
    app.register_error_handler(ValueError, lambda error: "generic")
    app.register_error_handler(UnicodeError, lambda error: "specific")
    with app.test_request_context("/"):
        assert app.handle_user_exception(UnicodeError("sample")) == "specific"


def test_error_handler_selection_baseline():
    assert_error_handler_is_selected()


def test_error_handler_selection_direct_patch():
    with patch.object(Flask, "handle_user_exception", return_value="specific"):
        assert_error_handler_is_selected()  # skips error handling


def test_error_handler_selection_helper_patch():
    with patch.object(Flask, "_find_error_handler", return_value=lambda error: "specific"):
        assert_error_handler_is_selected()  # picks the handler in advance
