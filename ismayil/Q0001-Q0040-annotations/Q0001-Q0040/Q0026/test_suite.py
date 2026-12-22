import click
import pytest
from click.testing import CliRunner


@pytest.fixture
def group() -> click.Group:
    return click.Group(
        name="cli",
        commands=[click.Command("sync"), click.Command("other")],
    )


def test_exact_match_takes_precedence_over_token_normalization(group):
    normalizations = []

    def normalize(token):
        normalizations.append(token)
        return "other"

    ctx = click.Context(
        group, info_name="cli", token_normalize_func=normalize
    )

    name, command, remaining = group.resolve_command(
        ctx, ["sync", "--force", "item"]
    )

    assert name == "sync"
    assert command is group.commands["sync"]
    assert remaining == ["--force", "item"]
    assert normalizations == []


def test_missing_exact_match_is_retried_with_normalized_token(group):
    normalizations = []

    def normalize(token):
        normalizations.append(token)
        return token.lower()

    ctx = click.Context(
        group, info_name="cli", token_normalize_func=normalize
    )

    name, command, remaining = group.resolve_command(
        ctx, ["SYNC", "--force", "Item"]
    )

    assert name == "sync"
    assert command is group.commands["sync"]
    assert remaining == ["--force", "Item"]
    assert normalizations == ["SYNC"]


def test_first_argument_is_stringified_without_changing_remaining_args(group):
    ctx = click.Context(group, info_name="cli")

    name, command, remaining = group.resolve_command(
        ctx, [b"sync", b"--force"]
    )

    assert name == "sync"
    assert command is group.commands["sync"]
    assert remaining == [b"--force"]


def test_unresolved_command_raises_no_such_command_after_normalization(group):
    ctx = click.Context(
        group, info_name="cli", token_normalize_func=str.lower
    )

    with pytest.raises(click.NoSuchCommand) as caught:
        group.resolve_command(ctx, ["MISSING", "ignored"])

    error = caught.value
    assert error.command_name == "missing"
    assert error.ctx is ctx
    assert set(error.possibilities) == {"sync", "other"}
    assert "No such command 'missing'." in str(error)


def test_resilient_parsing_returns_an_unresolved_result(group):
    ctx = click.Context(group, info_name="cli", resilient_parsing=True)

    assert group.resolve_command(ctx, ["absent", "--kept"]) == (
        None,
        None,
        ["--kept"],
    )


def test_option_shaped_unknown_token_is_reparsed(group):
    ctx = click.Context(group, info_name="cli")

    with pytest.raises(click.NoSuchOption) as caught:
        group.resolve_command(ctx, ["--not-an-option"])

    assert caught.value.option_name == "--not-an-option"
    assert caught.value.ctx is ctx
    assert "No such option: --not-an-option" in str(caught.value)


def test_real_group_workflow_normalizes_and_reports_unresolved_commands():
    received = []

    def sync(value):
        received.append(value)
        click.echo(f"synced:{value}")

    cli = click.Group(
        name="cli",
        commands=[
            click.Command(
                "sync",
                callback=sync,
                params=[click.Argument(["value"])],
            )
        ],
        context_settings={"token_normalize_func": str.lower},
    )
    runner = CliRunner()

    resolved = runner.invoke(cli, ["SYNC", "MixedCase"])

    assert resolved.exit_code == 0, resolved.output
    assert resolved.output == "synced:MixedCase\n"
    assert received == ["MixedCase"]

    missing = runner.invoke(cli, ["ABSENT"])

    assert missing.exit_code == 2
    assert "Error: No such command 'absent'." in missing.output
    assert received == ["MixedCase"]
