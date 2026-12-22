import click
import pytest
from click.testing import CliRunner


@pytest.fixture
def runner():
    return CliRunner()


def test_regular_group_runs_subcommand_and_processes_its_result(runner):
    events = []

    @click.group()
    @click.option("--label", default="default")
    def cli(label):
        events.append(("group", label))
        return "unused-group-return"

    @cli.command()
    @click.argument("word")
    def child(word):
        ctx = click.get_current_context()
        events.append(("child", word, ctx.parent.invoked_subcommand))
        return word.upper()

    @cli.result_callback()
    def finish(value, label):
        events.append(("result", value, label))
        return f"{label}:{value}"

    result = runner.invoke(cli, ["--label", "run", "child", "hello"])

    assert result.exit_code == 0, result.output
    assert result.return_value == "run:HELLO"
    assert events == [
        ("group", "run"),
        ("child", "hello", "child"),
        ("result", "HELLO", "run"),
    ]


@pytest.mark.parametrize(
    ("chain", "expected_value"),
    [(False, "group-value"), (True, [])],
)
def test_invoke_without_command_distinguishes_regular_and_chained_results(
    runner, chain, expected_value
):
    events = []

    def callback():
        events.append(("group",))
        return "group-value"

    def process_result(value):
        events.append(("result", value))
        return {"received": value}

    cli = click.Group(
        name="standalone",
        callback=callback,
        result_callback=process_result,
        chain=chain,
        invoke_without_command=True,
    )

    result = runner.invoke(cli, [])

    assert result.exit_code == 0, result.output
    assert result.return_value == {"received": expected_value}
    assert events == [("group",), ("result", expected_value)]


@pytest.mark.parametrize("chain", [False, True])
def test_missing_required_subcommand_is_a_usage_error(runner, chain):
    events = []

    def callback():
        events.append("group")

    def process_result(value):
        events.append("result")
        return value

    cli = click.Group(
        name="needs-command",
        callback=callback,
        result_callback=process_result,
        chain=chain,
        no_args_is_help=False,
    )

    result = runner.invoke(cli, [])

    assert result.exit_code == 2
    assert "Error: Missing command." in result.stderr
    assert events == []


def test_chained_group_collects_subcommand_results_in_invocation_order(runner):
    events = []

    @click.group(chain=True)
    def pipeline():
        ctx = click.get_current_context()
        events.append(("group", ctx.invoked_subcommand))

    @pipeline.command()
    @click.argument("word")
    def upper(word):
        events.append(("upper", word))
        return word.upper()

    @pipeline.command()
    @click.argument("word")
    def reverse(word):
        events.append(("reverse", word))
        return word[::-1]

    @pipeline.result_callback()
    def collect(values):
        events.append(("result", tuple(values)))
        return values

    result = runner.invoke(
        pipeline, ["upper", "hello", "reverse", "abc"]
    )

    assert result.exit_code == 0, result.output
    assert result.return_value == ["HELLO", "cba"]
    assert events == [
        ("group", "*"),
        ("upper", "hello"),
        ("reverse", "abc"),
        ("result", ("HELLO", "cba")),
    ]


@pytest.mark.parametrize(
    ("chain", "args", "expected_events"),
    [
        (False, ["absent"], []),
        (True, ["known", "absent"], ["group"]),
    ],
)
def test_unknown_command_prevents_subcommand_execution(
    runner, chain, args, expected_events
):
    events = []

    def group_callback():
        events.append("group")

    def known_callback():
        events.append("known")

    cli = click.Group(
        name="cli",
        callback=group_callback,
        chain=chain,
        no_args_is_help=False,
    )
    cli.add_command(click.Command("known", callback=known_callback))

    result = runner.invoke(cli, args)

    assert result.exit_code == 2
    assert "Error: No such command 'absent'." in result.stderr
    assert events == expected_events


def test_command_resolution_uses_normalization_and_canonical_invoked_name(runner):
    observed = []

    def child_callback():
        ctx = click.get_current_context()
        observed.append((ctx.info_name, ctx.parent.invoked_subcommand))
        return "ok"

    cli = click.Group(
        name="cli",
        context_settings={"token_normalize_func": str.lower},
    )
    cli.add_command(click.Command("child", callback=child_callback))

    result = runner.invoke(cli, ["CHILD"])

    assert result.exit_code == 0, result.output
    assert result.return_value == "ok"
    assert observed == [("child", "child")]
