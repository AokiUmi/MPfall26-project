from unittest.mock import patch

import pytest
from click import Command, Option


def assert_main_dispatches_parsed_option():
    command = Command("demo", params=[Option(["--count"], type=int)], callback=lambda count: count * 2)
    assert command.main(["--count", "3"], prog_name="demo", standalone_mode=False) == 6


def test_main_dispatch_baseline():
    assert_main_dispatches_parsed_option()


def test_main_dispatch_direct_patch():
    with patch.object(Command, "main", return_value=6):
        assert_main_dispatches_parsed_option()


def test_main_dispatch_helper_patch():
    with patch.object(Command, "invoke", return_value=6):
        assert_main_dispatches_parsed_option()


@pytest.mark.parametrize("scope", ["parsed-value", "callback-result"])
def test_main_parse_or_dispatch_with_controlled_invoke(scope):
    command = Command("demo", params=[Option(["--count"], type=int)], callback=lambda count: count * 2)
    with patch.object(Command, "invoke", autospec=True, return_value=6) as invoke:
        result = command.main(["--count", "3"], prog_name="demo", standalone_mode=False)

    if scope == "parsed-value":
        invoke.assert_called_once()
        assert invoke.call_args.args[1].params["count"] == 3
    else:
        assert result == 6
