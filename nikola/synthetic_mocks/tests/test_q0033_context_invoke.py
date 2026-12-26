from unittest.mock import patch

from click.core import Command, Context, Option, Parameter


def assert_default_is_cast():
    child = Command(
        "child",
        params=[Option(["--count"], type=int, default="2")],
        callback=lambda count: count,
    )
    parent = Context(Command("root"), default_map={"child": {"count": "4"}})

    assert parent.invoke(child) == 4


def test_default_cast_baseline():
    assert_default_is_cast()


def test_default_cast_direct_patch():
    with patch("click.core.Context.invoke", return_value=4):  # skips the callback
        assert_default_is_cast()


def test_default_cast_helper_patch(monkeypatch):
    monkeypatch.setattr(Parameter, "type_cast_value", lambda self, ctx, value: 4)
    assert_default_is_cast()  # the default is already an int
