import click
import pytest
from click.testing import CliRunner


@pytest.fixture
def runner():
    return CliRunner()


def test_group_invokes_subcommand_and_processes_its_result(runner):
    events = []

    @click.group()
    @click.option("--prefix", default="group")
    @click.pass_context
    def cli(ctx, prefix):
        events.append(("group", prefix, ctx.invoked_subcommand))
        return "group-result-is-ignored"

    @cli.command()
    @click.argument("value")
    def sub(value):
        events.append(("sub", value))
        return value.upper()

    @cli.result_callback()
    @click.pass_context
    def process(ctx, value, prefix):
        events.append(("result", value, prefix, ctx.invoked_subcommand))
        return f"{prefix}:{value}"

    result = runner.invoke(
        cli,
        ["--prefix", "p", "sub", "hello"],
        standalone_mode=False,
    )

    assert result.exit_code == 0
    assert result.return_value == "p:HELLO"
    assert events == [
        ("group", "p", "sub"),
        ("sub", "hello"),
        ("result", "HELLO", "p", "sub"),
    ]


@pytest.mark.parametrize(
    ("chain", "expected_callback_value"),
    [
        (False, "group-result"),
        (True, []),
    ],
)
def test_invoke_without_command_processes_group_result_or_empty_chain(
    runner, chain, expected_callback_value
):
    calls = []

    def group_callback():
        calls.append("group")
        return "group-result"

    def process_result(value):
        calls.append(("result", value))
        return {"processed": value}

    cli = click.Group(
        name="cli",
        callback=group_callback,
        result_callback=process_result,
        invoke_without_command=True,
        chain=chain,
    )

    result = runner.invoke(cli, [], standalone_mode=False)

    assert result.exit_code == 0
    assert result.return_value == {"processed": expected_callback_value}
    assert calls == ["group", ("result", expected_callback_value)]


def test_chained_group_invokes_all_subcommands_and_processes_result_list(runner):
    events = []

    @click.group(chain=True)
    @click.option("--verbose", is_flag=True)
    @click.pass_context
    def cli(ctx, verbose):
        events.append(("group", verbose, ctx.invoked_subcommand))

    @cli.command()
    @click.option("--count", type=int, default=1)
    @click.argument("value")
    def repeat(value, count):
        events.append(("repeat", value, count))
        return value * count

    @cli.command()
    @click.option("--upper/--no-upper", default=False)
    @click.argument("text")
    def render(text, upper):
        events.append(("render", text, upper))
        return text.upper() if upper else text

    @cli.result_callback()
    @click.pass_context
    def collect(ctx, results, verbose):
        events.append(("result", results, verbose, ctx.invoked_subcommand))
        return tuple(results)

    result = runner.invoke(
        cli,
        [
            "--verbose",
            "repeat",
            "--count",
            "2",
            "ha",
            "render",
            "--upper",
            "done",
        ],
        standalone_mode=False,
    )

    assert result.exit_code == 0
    assert result.return_value == ("haha", "DONE")
    assert events == [
        ("group", True, "*"),
        ("repeat", "ha", 2),
        ("render", "done", True),
        ("result", ["haha", "DONE"], True, "*"),
    ]


@pytest.mark.parametrize(
    ("argv", "expected_message"),
    [
        ([], "Error: Missing command."),
        (["not-registered"], "Error: No such command 'not-registered'."),
    ],
)
def test_missing_or_unknown_command_fails_before_callbacks(
    runner, argv, expected_message
):
    calls = []

    def group_callback():
        calls.append("group")

    def process_result(value):
        calls.append(("result", value))

    cli = click.Group(
        name="cli",
        callback=group_callback,
        result_callback=process_result,
        no_args_is_help=False,
    )

    @cli.command()
    def known():
        calls.append("known")

    result = runner.invoke(cli, argv)

    assert result.exit_code == 2
    assert "Usage: cli" in result.output
    assert expected_message in result.output
    assert calls == []


def test_default_no_args_is_help_short_circuits_all_callbacks(runner):
    calls = []

    def group_callback():
        calls.append("group")

    def process_result(value):
        calls.append(("result", value))

    cli = click.Group(
        name="cli",
        callback=group_callback,
        result_callback=process_result,
    )

    @cli.command()
    def known():
        calls.append("known")

    result = runner.invoke(cli, [])

    assert result.exit_code == 0
    assert "Usage: cli" in result.output
    assert "Show this message and exit." in result.output
    assert calls == []


def test_resolve_command_uses_context_token_normalization(runner):
    invoked_subcommands = []

    @click.group(context_settings={"token_normalize_func": str.lower})
    @click.pass_context
    def cli(ctx):
        invoked_subcommands.append(ctx.invoked_subcommand)

    @cli.command()
    def sync():
        click.echo("synchronized")
        return 17

    result = runner.invoke(cli, ["SYNC"], standalone_mode=False)

    assert result.exit_code == 0
    assert result.output == "synchronized\n"
    assert result.return_value == 17
    assert invoked_subcommands == ["sync"]


def test_chain_resolves_all_contexts_before_running_any_subcommand(runner):
    calls = []

    @click.group(chain=True)
    def cli():
        calls.append("group")

    @cli.command()
    def first():
        calls.append("first")

    @cli.result_callback()
    def collect(results):
        calls.append(("result", results))
        return results

    result = runner.invoke(cli, ["first", "absent"])

    assert result.exit_code == 2
    assert "Error: No such command 'absent'." in result.output
    assert calls == ["group"]


def test_chain_stops_on_subcommand_exception_and_skips_result_callback(runner):
    calls = []

    @click.group(chain=True)
    def cli():
        calls.append("group")

    @cli.command()
    def first():
        calls.append("first")
        return "first-result"

    @cli.command()
    def explode():
        calls.append("explode")
        raise RuntimeError("subcommand failed")

    @cli.command()
    def last():
        calls.append("last")

    @cli.result_callback()
    def collect(results):
        calls.append(("result", results))
        return results

    result = runner.invoke(
        cli,
        ["first", "explode", "last"],
        standalone_mode=False,
    )

    assert result.exit_code == 1
    assert isinstance(result.exception, RuntimeError)
    assert str(result.exception) == "subcommand failed"
    assert calls == ["group", "first", "explode"]
