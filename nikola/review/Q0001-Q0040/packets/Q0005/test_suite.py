import io
import os
import pdb
import sys
import types

import click
import pytest
from click import _compat, formatting, termui, utils
from click.testing import CliRunner


def test_invoke_captures_separate_and_mixed_output():
    def callback():
        click.echo("first")
        click.echo("second", err=True)
        click.echo("third")

    runner = CliRunner()
    result = runner.invoke(click.Command("output", callback=callback))

    assert result.runner is runner
    assert result.exit_code == 0
    assert result.exception is None
    assert result.return_value is None
    assert result.stdout_bytes == b"first\nthird\n"
    assert result.stderr_bytes == b"second\n"
    assert result.output_bytes == b"first\nsecond\nthird\n"
    assert result.stdout == "first\nthird\n"
    assert result.stderr == "second\n"
    assert result.output == "first\nsecond\nthird\n"


def test_invoke_parses_string_args_and_empty_args_ignore_sys_argv(monkeypatch):
    @click.command()
    @click.argument("first", required=False, default="missing")
    @click.argument("second", required=False, default="empty")
    def cli(first, second):
        click.echo(f"{first}|{second}")

    runner = CliRunner()
    result = runner.invoke(cli, 'one "two words"')
    assert result.output == "one|two words\n"

    monkeypatch.setattr(sys, "argv", ["host-program", "host-first", "host-second"])
    for args in (None, [], ""):
        result = runner.invoke(cli, args)
        assert result.exit_code == 0
        assert result.output == "missing|empty\n"


def test_invoke_preserves_return_value_outside_standalone_mode():
    sentinel = object()

    def callback():
        return sentinel

    result = CliRunner().invoke(
        click.Command("return-value", callback=callback),
        standalone_mode=False,
    )

    assert result.return_value is sentinel
    assert result.exit_code == 0
    assert result.exception is None
    assert result.exc_info is None
    assert result.output_bytes == b""


@pytest.mark.parametrize(
    ("code", "expected_exit_code", "expected_output"),
    [
        (None, 0, ""),
        (0, 0, ""),
        (3, 3, ""),
        ("fatal", 1, "fatal\n"),
    ],
    ids=["none", "zero", "nonzero", "non-integer"],
)
def test_invoke_system_exit_semantics(code, expected_exit_code, expected_output):
    def callback():
        raise SystemExit(code)

    result = CliRunner().invoke(click.Command("exit", callback=callback))

    assert result.exit_code == expected_exit_code
    assert result.output == expected_output
    assert result.stdout == expected_output
    assert result.stderr == ""

    if expected_exit_code == 0:
        assert result.exception is None
    else:
        assert isinstance(result.exception, SystemExit)
        assert result.exception.code == code
        assert result.exc_info is not None
        assert result.exc_info[0] is SystemExit


@pytest.mark.parametrize(
    ("runner_default", "override", "propagates"),
    [
        (True, None, False),
        (False, None, True),
        (False, True, False),
        (True, False, True),
    ],
    ids=[
        "runner-catches",
        "runner-propagates",
        "invoke-enables-catching",
        "invoke-disables-catching",
    ],
)
def test_invoke_exception_capture_precedence_and_restoration(
    monkeypatch, runner_default, override, propagates
):
    env_key = "CLICK_TEST_EXCEPTION_ENV"
    monkeypatch.delenv(env_key, raising=False)
    original_streams = (sys.stdin, sys.stdout, sys.stderr)
    error = RuntimeError("kaboom")

    def callback():
        assert os.environ[env_key] == "inside"
        click.echo("before-error")
        raise error

    runner = CliRunner(
        env={env_key: "inside"}, catch_exceptions=runner_default
    )
    kwargs = {} if override is None else {"catch_exceptions": override}
    cli = click.Command("failure", callback=callback)

    if propagates:
        with pytest.raises(RuntimeError) as caught:
            runner.invoke(cli, **kwargs)
        assert caught.value is error
    else:
        result = runner.invoke(cli, **kwargs)
        assert result.exit_code == 1
        assert result.exception is error
        assert result.output == "before-error\n"
        assert result.stderr == ""
        assert result.exc_info is not None
        assert result.exc_info[0] is RuntimeError
        assert result.exc_info[1] is error
        assert isinstance(result.exc_info[2], types.TracebackType)

    assert env_key not in os.environ
    assert (sys.stdin, sys.stdout, sys.stderr) == original_streams


def test_invoke_reports_click_usage_errors_on_stderr():
    @click.command()
    @click.option("--count", type=int)
    def cli(count):
        click.echo(count)

    result = CliRunner().invoke(cli, ["--count", "not-an-integer"])

    assert result.exit_code == 2
    assert isinstance(result.exception, SystemExit)
    assert result.exception.code == 2
    assert result.stdout == ""
    assert result.output == result.stderr
    assert result.stderr.startswith(
        "Usage: cli [OPTIONS]\nTry 'cli --help' for help.\n\n"
    )
    assert result.stderr.endswith(
        "Error: Invalid value for '--count': "
        "'not-an-integer' is not a valid integer.\n"
    )


def test_invoke_isolates_visible_and_hidden_prompt_input():
    def callback():
        name = click.prompt("Name")
        token = click.prompt("Token", hide_input=True)
        click.echo(f"{name}:{len(token)}")

    result = CliRunner().invoke(
        click.Command("prompts", callback=callback),
        input=b"Ada\ns3cret\n",
    )

    assert result.exit_code == 0
    assert result.output == "Name: Ada\nToken: \nAda:6\n"
    assert result.stdout == result.output
    assert result.stderr == ""


@pytest.mark.parametrize(
    ("echo_stdin", "expected"),
    [(False, "hé\n"), (True, "hé\nhé\n")],
)
def test_invoke_echo_stdin_controls_input_echo(echo_stdin, expected):
    def callback():
        click.echo(sys.stdin.read(), nl=False)

    result = CliRunner(echo_stdin=echo_stdin).invoke(
        click.Command("stdin", callback=callback), input="hé\n"
    )

    assert result.exit_code == 0
    assert result.stdout == expected
    assert result.output == expected
    assert result.stdout_bytes == expected.encode("utf-8")


@pytest.mark.parametrize(
    ("isolated_color", "echo_color", "expected"),
    [
        (False, None, "alert\n"),
        (True, None, "\x1b[31malert\x1b[0m\n"),
        (True, False, "alert\n"),
        (False, True, "\x1b[31malert\x1b[0m\n"),
    ],
    ids=["strip", "keep", "command-strips", "command-keeps"],
)
def test_invoke_color_default_and_command_override(
    isolated_color, echo_color, expected
):
    def callback():
        click.echo(click.style("alert", fg="red"), color=echo_color)

    result = CliRunner().invoke(
        click.Command("color", callback=callback),
        color=isolated_color,
    )

    assert result.exit_code == 0
    assert result.output == expected
    assert result.stdout == expected
    assert result.stderr == ""


def test_invoke_environment_precedence_and_restoration(monkeypatch):
    shared = "CLICK_TEST_ENV_SHARED"
    runner_only = "CLICK_TEST_ENV_RUNNER_ONLY"
    removed = "CLICK_TEST_ENV_REMOVED"
    invocation_only = "CLICK_TEST_ENV_INVOCATION_ONLY"

    monkeypatch.setenv(shared, "outside")
    monkeypatch.setenv(removed, "outside-removed")
    monkeypatch.delenv(runner_only, raising=False)
    monkeypatch.delenv(invocation_only, raising=False)

    def callback():
        values = [
            os.environ.get(key, "<unset>")
            for key in (shared, runner_only, removed, invocation_only)
        ]
        click.echo("|".join(values))

    runner = CliRunner(
        env={
            shared: "runner",
            runner_only: "from-runner",
            removed: "runner-removed",
        }
    )
    result = runner.invoke(
        click.Command("environment", callback=callback),
        env={
            shared: "from-invoke",
            removed: None,
            invocation_only: "from-invoke-only",
        },
    )

    assert result.exit_code == 0
    assert result.output == (
        "from-invoke|from-runner|<unset>|from-invoke-only\n"
    )
    assert os.environ[shared] == "outside"
    assert os.environ[removed] == "outside-removed"
    assert runner_only not in os.environ
    assert invocation_only not in os.environ


def test_make_env_copies_and_applies_overrides_and_default_prog_names():
    base = {"A": "runner-a", "B": "runner-b"}
    runner = CliRunner(env=base)

    merged = runner.make_env({"B": "invoke-b", "C": None})

    assert merged == {"A": "runner-a", "B": "invoke-b", "C": None}
    assert merged is not runner.env
    assert base == {"A": "runner-a", "B": "runner-b"}
    merged["A"] = "changed"
    assert runner.env["A"] == "runner-a"
    assert runner.make_env() == base
    assert runner.get_default_prog_name(click.Command("named")) == "named"
    assert runner.get_default_prog_name(click.Command(None)) == "root"


@pytest.mark.parametrize(
    ("name", "prog_name", "expected_prog_name"),
    [
        ("named-command", None, "named-command"),
        (None, None, "root"),
        (None, "custom-name", "custom-name"),
    ],
)
def test_invoke_help_uses_default_or_explicit_prog_name(
    name, prog_name, expected_prog_name
):
    cli = click.Command(name, callback=lambda: None)
    kwargs = {} if prog_name is None else {"prog_name": prog_name}

    result = CliRunner().invoke(cli, ["--help"], **kwargs)

    assert result.exit_code == 0
    assert result.output.splitlines()[0] == (
        f"Usage: {expected_prog_name} [OPTIONS]"
    )
    assert result.stderr == ""


def test_isolation_restores_process_state_after_an_exception(monkeypatch):
    env_key = "CLICK_TEST_ISOLATION_ENV"
    monkeypatch.setenv(env_key, "outside")

    old_stdin, old_stdout, old_stderr = sys.stdin, sys.stdout, sys.stderr
    old_visible = termui.visible_prompt_func
    old_hidden = termui.hidden_prompt_func
    old_getchar = termui._getchar
    old_utils_strip = utils.should_strip_ansi
    old_compat_strip = _compat.should_strip_ansi
    old_forced_width = formatting.FORCED_WIDTH
    old_pdb_init = pdb.Pdb.__init__
    captured = None

    with pytest.raises(RuntimeError, match="leave isolation"):
        with CliRunner().isolation(
            input="hé\n", env={env_key: "inside"}
        ) as captured:
            assert os.environ[env_key] == "inside"
            assert sys.stdin.name == "<stdin>"
            assert sys.stdout.name == "<stdout>"
            assert sys.stderr.name == "<stderr>"
            assert sys.stdin.read() == "hé\n"
            assert formatting.FORCED_WIDTH == 80
            assert termui.visible_prompt_func is not old_visible
            assert termui.hidden_prompt_func is not old_hidden
            assert termui._getchar is not old_getchar
            assert utils.should_strip_ansi() is True
            assert utils.should_strip_ansi(color=True) is False
            assert _compat.should_strip_ansi() is True
            assert pdb.Pdb.__init__ is not old_pdb_init

            sys.stdout.write("out")
            sys.stdout.flush()
            sys.stderr.write("err")
            sys.stderr.flush()
            raise RuntimeError("leave isolation")

    assert os.environ[env_key] == "outside"
    assert sys.stdin is old_stdin
    assert sys.stdout is old_stdout
    assert sys.stderr is old_stderr
    assert termui.visible_prompt_func is old_visible
    assert termui.hidden_prompt_func is old_hidden
    assert termui._getchar is old_getchar
    assert utils.should_strip_ansi is old_utils_strip
    assert _compat.should_strip_ansi is old_compat_strip
    assert formatting.FORCED_WIDTH == old_forced_width
    assert pdb.Pdb.__init__ is old_pdb_init
    assert captured is not None
    assert captured[0].getvalue() == b"out"
    assert captured[1].getvalue() == b"err"
    assert captured[2].getvalue() == b"outerr"


def test_isolation_pdb_defaults_to_terminal_and_honors_explicit_streams(
    monkeypatch,
):
    terminal_in = io.StringIO()
    terminal_out = io.StringIO()
    monkeypatch.setattr(sys, "__stdin__", terminal_in)
    monkeypatch.setattr(sys, "__stdout__", terminal_out)

    with CliRunner().isolation():
        default_debugger = pdb.Pdb(readrc=False)
        assert default_debugger.stdin is terminal_in
        assert default_debugger.stdout is terminal_out

        explicit_in = io.StringIO()
        explicit_out = io.StringIO()
        explicit_debugger = pdb.Pdb(
            stdin=explicit_in, stdout=explicit_out, readrc=False
        )
        assert explicit_debugger.stdin is explicit_in
        assert explicit_debugger.stdout is explicit_out


def test_runner_rejects_unknown_capture_mode():
    with pytest.raises(ValueError, match="Choose from 'sys' or 'fd'"):
        CliRunner(capture="unknown")


@pytest.mark.skipif(sys.platform == "win32", reason="fd capture requires POSIX")
def test_fd_capture_merges_python_and_raw_descriptor_output():
    def callback():
        click.echo("py-out")
        click.echo("py-err", err=True)
        assert os.write(1, b"raw-out\n") == len(b"raw-out\n")
        assert os.write(2, b"raw-err\n") == len(b"raw-err\n")

    result = CliRunner(capture="fd").invoke(
        click.Command("fd-output", callback=callback)
    )

    assert result.exit_code == 0
    assert result.stdout_bytes == b"py-out\nraw-out\n"
    assert result.stderr_bytes == b"py-err\nraw-err\n"
    assert result.output_bytes == (
        b"py-out\npy-err\nraw-out\nraw-err\n"
    )
