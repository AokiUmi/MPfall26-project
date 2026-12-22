import errno
import io
import os
import sys

import click
import pytest
from click.testing import CliRunner
from click.utils import _PacifyFlushWrapper


@pytest.fixture(autouse=True)
def clear_ambient_completion_requests(monkeypatch):
    for name in tuple(os.environ):
        if name.startswith("_") and name.endswith("_COMPLETE"):
            monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    ("standalone_mode", "expected_return"),
    [
        (True, None),
        (False, {"text": "Ada!", "count": 2}),
    ],
    ids=["standalone-discards-return", "non-standalone-returns-value"],
)
def test_clirunner_parses_and_executes_command(
    standalone_mode, expected_return
):
    calls = []

    @click.command()
    @click.option("--count", type=int, default=1)
    @click.option("--loud", is_flag=True)
    @click.argument("name")
    def greet(name, count, loud):
        text = f"{name}!" if loud else name
        calls.append((name, count, loud))
        click.echo("\n".join([text] * count))
        return {"text": text, "count": count}

    result = CliRunner().invoke(
        greet,
        ["--count", "2", "--loud", "Ada"],
        standalone_mode=standalone_mode,
    )

    assert result.exit_code == 0
    assert result.exception is None
    assert result.output == "Ada!\nAda!\n"
    assert result.return_value == expected_return
    assert calls == [("Ada", 2, True)]


@pytest.mark.parametrize(
    "value",
    [
        None,
        0,
        1,
        "1",
        pytest.param([None, None], id="chained-results"),
    ],
)
def test_callback_return_value_does_not_control_standalone_exit(value, capsys):
    command = click.Command("cmd", callback=lambda: value)

    returned = command.main(
        args=(), prog_name="cmd", standalone_mode=False
    )
    assert returned is value

    with pytest.raises(SystemExit) as caught:
        command.main(args=[], prog_name="cmd")

    assert caught.value.code == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


@pytest.mark.parametrize("code", [0, 7])
def test_explicit_context_exit_code_in_both_modes(code):
    @click.command()
    @click.pass_context
    def command(ctx):
        ctx.exit(code)

    assert (
        command.main(args=[], prog_name="cmd", standalone_mode=False)
        == code
    )

    with pytest.raises(SystemExit) as caught:
        command.main(args=[], prog_name="cmd")

    assert caught.value.code == code


@pytest.mark.parametrize(
    ("args", "error_type", "expected_message"),
    [
        ([], click.MissingParameter, "Missing argument 'VALUE'."),
        (
            ["not-an-int"],
            click.BadParameter,
            "'not-an-int' is not a valid integer",
        ),
        (
            ["1", "extra"],
            click.UsageError,
            "Got unexpected extra argument (extra)",
        ),
        (
            ["1", "extra", "more"],
            click.UsageError,
            "Got unexpected extra arguments (extra more)",
        ),
        (["--unknown"], click.NoSuchOption, "No such option: --unknown"),
    ],
)
def test_usage_errors_standalone_and_non_standalone(
    args, error_type, expected_message, capsys
):
    calls = []

    @click.command()
    @click.argument("value", type=int)
    def cli(value):
        calls.append(value)
        return value

    result = CliRunner().invoke(cli, args)

    assert result.exit_code == 2
    assert isinstance(result.exception, SystemExit)
    assert result.exception.code == 2
    assert result.stdout == ""
    assert result.stderr.startswith("Usage: cli [OPTIONS] VALUE\n")
    assert "Try 'cli --help' for help." in result.stderr
    assert expected_message in result.stderr
    assert calls == []

    with pytest.raises(error_type) as caught:
        cli.main(args=args, prog_name="cli", standalone_mode=False)

    assert caught.value.exit_code == 2
    assert expected_message in str(caught.value)
    assert calls == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


@pytest.mark.parametrize(
    ("args", "no_args_is_help"),
    [(["--help"], False), ([], True)],
    ids=["eager-help", "no-args-is-help"],
)
def test_help_paths_exit_successfully_without_invoking_callback(
    args, no_args_is_help
):
    calls = []

    def callback(value):
        calls.append(value)

    command = click.Command(
        "tool",
        callback=callback,
        params=[click.Argument(["value"], required=True)],
        help="Useful help text.",
        no_args_is_help=no_args_is_help,
    )

    result = CliRunner().invoke(command, args)

    assert result.exit_code == 0
    assert result.exception is None
    assert result.return_value is None
    assert "Usage: tool [OPTIONS] VALUE" in result.output
    assert "Useful help text." in result.output
    assert calls == []


def test_regular_click_exception_uses_message_and_custom_exit_code(capsys):
    class DeliberateFailure(click.ClickException):
        exit_code = 9

    @click.command()
    def cli():
        raise DeliberateFailure("deliberate failure")

    result = CliRunner().invoke(cli, [])

    assert result.exit_code == 9
    assert isinstance(result.exception, SystemExit)
    assert result.exception.code == 9
    assert result.stdout == ""
    assert result.stderr == "Error: deliberate failure\n"
    assert "Usage:" not in result.stderr

    with pytest.raises(DeliberateFailure, match="deliberate failure"):
        cli.main(args=[], prog_name="cli", standalone_mode=False)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


@pytest.mark.parametrize(
    ("exception_type", "prefix"),
    [
        (click.Abort, ""),
        (EOFError, "\n"),
        (KeyboardInterrupt, "\n"),
    ],
)
def test_abort_and_terminal_interrupt_handling(
    exception_type, prefix, capsys
):
    error = exception_type()

    def callback():
        raise error

    command = click.Command("cmd", callback=callback)

    with pytest.raises(click.Abort) as caught:
        command.main(args=[], prog_name="cmd", standalone_mode=False)

    if exception_type is click.Abort:
        assert caught.value is error
    else:
        assert caught.value.__cause__ is error

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == prefix

    with pytest.raises(SystemExit) as exited:
        command.main(args=[], prog_name="cmd")

    assert exited.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"{prefix}Aborted!\n"


def test_context_settings_explicit_extra_and_cli_precedence():
    settings = {"default_map": {"name": "from-settings"}}
    command = click.Command(
        "show",
        callback=lambda name: name,
        params=[click.Option(["--name"])],
        context_settings=settings,
    )

    assert (
        command.main(args=[], prog_name="show", standalone_mode=False)
        == "from-settings"
    )
    assert (
        command.main(
            args=[],
            prog_name="show",
            standalone_mode=False,
            default_map={"name": "from-extra"},
        )
        == "from-extra"
    )
    assert (
        command.main(
            args=["--name", "from-cli"],
            prog_name="show",
            standalone_mode=False,
            default_map={"name": "from-extra"},
        )
        == "from-cli"
    )
    assert settings == {"default_map": {"name": "from-settings"}}


def test_none_args_uses_sys_argv(monkeypatch):
    @click.command()
    @click.argument("value", type=int)
    def double(value):
        return value * 2

    monkeypatch.setattr(sys, "argv", ["tool", "21"])

    assert double.main(prog_name="tool", standalone_mode=False) == 42


@pytest.mark.parametrize(
    ("prog_name", "complete_var", "environment_name"),
    [
        ("my-prog.py", None, "_MY_PROG_PY_COMPLETE"),
        ("tool", "CUSTOM_COMPLETE", "CUSTOM_COMPLETE"),
    ],
)
def test_shell_completion_exits_before_parsing_or_callback(
    prog_name, complete_var, environment_name, monkeypatch, capsys
):
    def unexpected_callback():
        raise AssertionError("callback must not run during completion")

    command = click.Command("cmd", callback=unexpected_callback)
    monkeypatch.setenv(environment_name, "bash_source")

    with pytest.raises(SystemExit) as caught:
        command.main(
            args=["--not-a-real-option"],
            prog_name=prog_name,
            complete_var=complete_var,
            standalone_mode=False,
        )

    assert caught.value.code == 0
    captured = capsys.readouterr()
    assert environment_name in captured.out
    assert "bash_complete" in captured.out
    assert captured.err == ""


@pytest.mark.parametrize("interrupt_type", [EOFError, KeyboardInterrupt])
def test_interrupt_during_error_reporting_preserves_intended_exit_code(
    interrupt_type, capsys
):
    class LateReportError(click.ClickException):
        exit_code = 23

        def show(self, file=None):
            raise interrupt_type()

    def callback():
        raise LateReportError("message is not written")

    command = click.Command("cmd", callback=callback)

    with pytest.raises(LateReportError):
        command.main(args=[], prog_name="cmd", standalone_mode=False)

    with pytest.raises(SystemExit) as caught:
        command.main(args=[], prog_name="cmd")

    assert caught.value.code == 23
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


@pytest.mark.parametrize("standalone_mode", [True, False])
def test_epipe_pacifies_streams_and_exits_with_failure(
    standalone_mode, monkeypatch
):
    stdout = io.StringIO()
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    def callback():
        raise OSError(errno.EPIPE, "broken pipe")

    command = click.Command("cmd", callback=callback)

    with pytest.raises(SystemExit) as caught:
        command.main(
            args=[], prog_name="cmd", standalone_mode=standalone_mode
        )

    assert caught.value.code == 1
    assert isinstance(sys.stdout, _PacifyFlushWrapper)
    assert isinstance(sys.stderr, _PacifyFlushWrapper)
    assert stdout.getvalue() == ""
    assert stderr.getvalue() == ""


@pytest.mark.parametrize("standalone_mode", [True, False])
def test_other_oserrors_propagate_unchanged(standalone_mode):
    error = OSError(errno.EACCES, "permission denied")

    def callback():
        raise error

    command = click.Command("cmd", callback=callback)

    with pytest.raises(OSError) as caught:
        command.main(
            args=[], prog_name="cmd", standalone_mode=standalone_mode
        )

    assert caught.value is error
