import click
import pytest
from click import termui
from click.exceptions import Abort
from click.testing import CliRunner
from click.types import Choice


def _confirm_command(**confirm_kwargs):
    @click.command()
    def cli():
        answer = termui.confirm("Continue?", **confirm_kwargs)
        click.echo(f"answer={answer}")

    return cli


@pytest.mark.parametrize(
    ("default", "typed", "expected"),
    [
        (False, "y\n", True),
        (False, "  YES  \n", True),
        (True, "n\n", False),
        (False, "No\n", False),
        (True, "\n", True),
        (False, "   \n", False),
    ],
)
def test_confirm_accepts_yes_no_and_defaults(default, typed, expected):
    default_marker = "Y/n" if default else "y/N"

    result = CliRunner().invoke(
        _confirm_command(default=default), input=typed
    )

    assert result.exit_code == 0
    assert result.exception is None
    assert result.stdout == (
        f"Continue? [{default_marker}]: answer={expected}\n"
    )
    assert result.stderr == ""


@pytest.mark.parametrize(
    ("default", "typed", "expected_output"),
    [
        (
            None,
            "\nunknown\ny\n",
            "Continue? [y/n]: Error: invalid input\n"
            "Continue? [y/n]: Error: invalid input\n"
            "Continue? [y/n]: answer=True\n",
        ),
        (
            True,
            "unknown\n\n",
            "Continue? [Y/n]: Error: invalid input\n"
            "Continue? [Y/n]: answer=True\n",
        ),
    ],
)
def test_confirm_reasks_after_invalid_input(default, typed, expected_output):
    result = CliRunner().invoke(
        _confirm_command(default=default), input=typed
    )

    assert result.exit_code == 0
    assert result.exception is None
    assert result.stdout == expected_output
    assert result.stderr == ""


def test_confirm_honors_prompt_suffix_and_hidden_default():
    result = CliRunner().invoke(
        _confirm_command(
            default=True,
            show_default=False,
            prompt_suffix=" => ",
        ),
        input="\n",
    )

    assert result.exit_code == 0
    assert result.exception is None
    assert result.stdout == "Continue? => answer=True\n"
    assert result.stderr == ""


def test_confirm_err_routes_prompts_and_validation_errors_to_stderr():
    result = CliRunner().invoke(
        _confirm_command(default=False, err=True),
        input="bad\ny\n",
    )

    assert result.exit_code == 0
    assert result.exception is None
    assert result.stdout == "answer=True\n"
    assert result.stderr == (
        "Continue? [y/N]: Error: invalid input\n"
        "Continue? [y/N]: "
    )


@pytest.mark.parametrize("typed", ["n\n", "\n"])
def test_confirm_negative_answer_or_negative_default_aborts(typed):
    result = CliRunner().invoke(
        _confirm_command(default=False, abort=True), input=typed
    )

    assert result.exit_code == 1
    assert result.stdout == "Continue? [y/N]: "
    assert result.stderr == "Aborted!\n"
    assert "answer=" not in result.stdout


def test_confirm_abort_option_allows_positive_answer():
    result = CliRunner().invoke(
        _confirm_command(default=False, abort=True), input="yes\n"
    )

    assert result.exit_code == 0
    assert result.exception is None
    assert result.stdout == "Continue? [y/N]: answer=True\n"
    assert result.stderr == ""


def test_confirm_eof_aborts_instead_of_using_default():
    result = CliRunner().invoke(
        _confirm_command(default=True),
        input="",
        standalone_mode=False,
    )

    assert result.exit_code == 1
    assert isinstance(result.exception, Abort)
    assert result.stdout == "Continue? [Y/n]: "
    assert result.stderr == ""


def test_confirm_converts_keyboard_interrupt_to_abort(monkeypatch):
    received_prompts = []

    def interrupted_prompt(prompt):
        received_prompts.append(prompt)
        raise KeyboardInterrupt

    monkeypatch.setattr(termui, "visible_prompt_func", interrupted_prompt)

    with pytest.raises(Abort):
        termui.confirm("Continue?")

    assert received_prompts == ["Continue? [y/N]: "]


@pytest.mark.parametrize(
    ("show_default", "default", "expected"),
    [
        (False, "Y/n", "Deploy?: "),
        (True, "Y/n", "Deploy? [Y/n]: "),
        ("the environment", "Y/n", "Deploy? [(the environment)]: "),
        (True, None, "Deploy?: "),
    ],
)
def test_build_prompt_default_rendering(show_default, default, expected):
    assert (
        termui._build_prompt(
            "Deploy?",
            ": ",
            show_default=show_default,
            default=default,
        )
        == expected
    )


def test_build_prompt_can_show_or_hide_choices():
    choice = Choice(["read", "write"])

    assert (
        termui._build_prompt("Mode", ": ", type=choice)
        == "Mode (read, write): "
    )
    assert (
        termui._build_prompt(
            "Mode", ": ", type=choice, show_choices=False
        )
        == "Mode: "
    )


@pytest.mark.parametrize(
    ("err", "expected_out", "expected_err"),
    [
        (False, "reading input\n", ""),
        (True, "", "reading input\n"),
    ],
)
def test_readline_prompt_strips_ansi_and_routes_prompt_output(
    err, expected_out, expected_err, capsys
):
    received_prompts = []

    def prompt(text):
        received_prompts.append(text)
        print("reading input")
        return "  yes  "

    value = termui._readline_prompt(
        prompt, "\x1b[31mDeploy?\x1b[0m: ", err=err
    )

    captured = capsys.readouterr()
    assert value == "  yes  "
    assert received_prompts == ["Deploy?: "]
    assert captured.out == expected_out
    assert captured.err == expected_err
