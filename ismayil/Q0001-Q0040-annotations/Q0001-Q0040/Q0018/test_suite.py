import pytest
from click import Argument
from click.core import Command, Context, Group
from click.exceptions import Exit, NoSuchCommand
from click.testing import CliRunner


def test_exact_match_skips_normalizer_and_preserves_remaining_args():
    command = Command("sync")
    group = Group("cli", commands=[command])
    normalized = []

    def normalize(token):
        normalized.append(token)
        return token.lower()

    ctx = Context(group, token_normalize_func=normalize)

    name, resolved, remaining = group.resolve_command(
        ctx, ["sync", "--force", "item"]
    )

    assert name == "sync"
    assert resolved is command
    assert remaining == ["--force", "item"]
    assert normalized == []


def test_lookup_is_retried_with_normalized_token():
    command = Command("sync")
    group = Group("cli", commands=[command])
    normalized = []

    def normalize(token):
        normalized.append(token)
        return token.lower()

    ctx = Context(group, token_normalize_func=normalize)

    name, resolved, remaining = group.resolve_command(ctx, ["SYNC", "payload"])

    assert name == "sync"
    assert resolved is command
    assert remaining == ["payload"]
    assert normalized == ["SYNC"]


def test_first_argument_is_converted_to_text_but_remaining_args_are_untouched():
    command = Command("sync")
    group = Group("cli", commands=[command])
    ctx = Context(group)

    name, resolved, remaining = group.resolve_command(
        ctx, [b"sync", b"--verbose"]
    )

    assert name == "sync"
    assert resolved is command
    assert remaining == [b"--verbose"]


def test_missing_command_raises_with_normalized_name_and_possibilities():
    group = Group("cli", commands=[Command("sync")])
    ctx = Context(group, token_normalize_func=str.lower)

    with pytest.raises(NoSuchCommand) as exc_info:
        group.resolve_command(ctx, ["SYCN", "ignored"])

    error = exc_info.value
    assert error.cmd_name == "sycn"
    assert list(error.possibilities) == ["sync"]
    assert error.ctx is ctx
    assert "No such command 'sycn'." in str(error)


@pytest.mark.parametrize("token", ["missing", "--missing"])
def test_resilient_parsing_returns_an_unresolved_result(token):
    group = Group("cli", commands=[Command("sync")])
    ctx = Context(
        group,
        resilient_parsing=True,
        token_normalize_func=str.lower,
    )

    result = group.resolve_command(ctx, [token, "tail"])

    assert result == (None, None, ["tail"])


def test_option_like_command_token_is_reparsed_for_group_help(capsys):
    group = Group(
        "cli",
        commands=[Command("sync")],
        help="Top-level group help.",
    )
    ctx = Context(group)

    with pytest.raises(Exit) as exc_info:
        group.resolve_command(ctx, ["--help"])

    assert exc_info.value.exit_code == 0
    output = capsys.readouterr().out
    assert "Usage:" in output
    assert "Top-level group help." in output
    assert "sync" in output


def test_normalized_resolution_dispatches_through_real_cli_workflow():
    received = []
    command = Command(
        "sync",
        params=[Argument(["items"], nargs=-1)],
        callback=lambda items: received.append(items),
    )
    group = Group("cli", commands=[command])

    result = CliRunner().invoke(
        group,
        ["SYNC", "one", "two"],
        token_normalize_func=str.lower,
    )

    assert result.exit_code == 0, result.output
    assert result.exception is None
    assert received == [("one", "two")]
    assert result.output == ""
