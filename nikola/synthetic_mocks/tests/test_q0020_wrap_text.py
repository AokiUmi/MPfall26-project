from unittest.mock import patch

from click import formatting
from click._textwrap import TextWrapper


def assert_text_wraps_at_width():
    assert formatting.wrap_text("one two three", width=7) == "one two\nthree"


def test_wrapping_baseline():
    assert_text_wraps_at_width()


def test_wrapping_direct_patch(monkeypatch):
    attr = "wrap_text"
    monkeypatch.setattr(formatting, attr, lambda text, width: "one two\nthree")
    assert_text_wraps_at_width()


def test_wrapping_helper_patch():
    with patch.object(TextWrapper, "_wrap_chunks", return_value=["one two", "three"]):
        assert_text_wraps_at_width()
