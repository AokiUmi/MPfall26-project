from unittest.mock import patch

from flask import Flask, cli


app = Flask("preferred")
application = Flask("secondary")


def assert_preferred_app_is_found():
    assert cli.locate_app(__name__, None) is app


def test_locate_preferred_app_baseline():
    assert_preferred_app_is_found()


def test_locate_preferred_app_direct_patch():
    with patch.object(cli, "locate_app", return_value=app):
        assert_preferred_app_is_found()


def test_locate_preferred_app_helper_patch():
    with patch("flask.cli.find_best_app", return_value=app):
        assert_preferred_app_is_found()
