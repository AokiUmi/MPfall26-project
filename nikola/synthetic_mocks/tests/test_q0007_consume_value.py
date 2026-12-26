from unittest.mock import patch

import pytest
from click.core import Argument, Command, Context, Parameter, ParameterSource


@pytest.fixture
def empty_env(monkeypatch):
    monkeypatch.setenv("CLICK_TEST_CONSUME_VALUE", "")


def assert_default_map_wins():
    parameter = Argument(
        ["value"], envvar="CLICK_TEST_CONSUME_VALUE", default="local-fallback"
    )
    ctx = Context(Command("demo"), info_name="demo", default_map={"value": "mapped"})

    value, source = parameter.consume_value(ctx, {})

    assert value == "mapped"
    assert source is ParameterSource.DEFAULT_MAP


def test_default_map_baseline(empty_env):
    assert_default_map_wins()


def test_default_map_direct_patch(empty_env, monkeypatch):
    monkeypatch.setattr(
        Parameter, "consume_value", lambda *args: ("mapped", ParameterSource.DEFAULT_MAP)
    )
    assert_default_map_wins()


def test_default_map_lookup_patch(empty_env):
    with patch.object(Context, "lookup_default", return_value="mapped"):
        assert_default_map_wins()


@pytest.mark.parametrize("command_line_wins", [True, False], ids=["command-line", "default-map"])
def test_override_or_default_map_with_controlled_lookup(empty_env, command_line_wins):
    parameter = Argument(["value"], envvar="CLICK_TEST_CONSUME_VALUE")
    ctx = Context(Command("demo"), default_map={"value": "mapped"})
    opts = {"value": "given"} if command_line_wins else {}

    with patch.object(Context, "lookup_default", return_value="mapped") as lookup:
        result = parameter.consume_value(ctx, opts)

    if command_line_wins:
        assert result == ("given", ParameterSource.COMMANDLINE)
        lookup.assert_not_called()
    else:
        assert result == ("mapped", ParameterSource.DEFAULT_MAP)
