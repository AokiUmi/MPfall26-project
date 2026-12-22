import click
import pytest
from click._utils import UNSET
from click.core import Command, Context, Parameter, ParameterSource
from click.testing import CliRunner


ENV_VAR = "CLICK_TEST_CONSUME_VALUE"
FIRST_ENV_VAR = "CLICK_TEST_CONSUME_VALUE_FIRST"
SECOND_ENV_VAR = "CLICK_TEST_CONSUME_VALUE_SECOND"


def make_context(default_map=None):
    return Context(Command("demo"), info_name="demo", default_map=default_map)


@pytest.mark.parametrize(
    ("args", "env_value", "default_map", "expected_output"),
    [
        (
            ["--count", "4"],
            "3",
            {"count": "2"},
            "4|COMMANDLINE\n",
        ),
        ([], "3", {"count": "2"}, "3|ENVIRONMENT\n"),
        ([], None, {"count": "2"}, "2|DEFAULT_MAP\n"),
        ([], None, {}, "1|DEFAULT\n"),
    ],
)
def test_precedence_through_command_workflow(
    monkeypatch, args, env_value, default_map, expected_output
):
    monkeypatch.delenv(ENV_VAR, raising=False)

    @click.command()
    @click.option("--count", type=int, envvar=ENV_VAR, default=1)
    def cli(count):
        source = click.get_current_context().get_parameter_source("count")
        click.echo(f"{count}|{source.name}")

    env = {} if env_value is None else {ENV_VAR: env_value}
    result = CliRunner().invoke(
        cli, args=args, env=env, default_map=default_map
    )

    assert result.exit_code == 0, result.output
    assert result.output == expected_output


@pytest.mark.parametrize("stored_value", [None, "", 0, False])
@pytest.mark.parametrize("location", ["commandline", "default_map", "default"])
def test_falsy_values_are_not_treated_as_missing(
    monkeypatch, location, stored_value
):
    opts = {}
    default = "local-fallback"

    if location == "commandline":
        opts = {"value": stored_value}
        default_map = {"value": "map-fallback"}
        monkeypatch.setenv(ENV_VAR, "environment-fallback")
        expected_source = ParameterSource.COMMANDLINE
    elif location == "default_map":
        default_map = {"value": stored_value}
        monkeypatch.delenv(ENV_VAR, raising=False)
        expected_source = ParameterSource.DEFAULT_MAP
    else:
        default = stored_value
        default_map = {}
        monkeypatch.delenv(ENV_VAR, raising=False)
        expected_source = ParameterSource.DEFAULT

    parameter = Parameter(["value"], envvar=ENV_VAR, default=default)
    value, source = parameter.consume_value(make_context(default_map), opts)

    assert value is stored_value
    assert source is expected_source


@pytest.mark.parametrize("opts", [{}, {"value": UNSET}])
def test_no_value_or_default_returns_internal_sentinel(opts):
    parameter = Parameter(["value"])

    value, source = parameter.consume_value(make_context(), opts)

    assert value is UNSET
    assert source is ParameterSource.DEFAULT


@pytest.mark.parametrize("mapped_value", ["mapped", None])
def test_default_map_callable_is_lazy_and_precedes_local_default(mapped_value):
    calls = []

    def mapped_default():
        calls.append("map")
        return mapped_value

    def local_default():
        calls.append("local")
        return "local"

    parameter = Parameter(["value"], default=local_default)
    ctx = make_context({"value": mapped_default})

    assert ctx.lookup_default("value", call=False) is mapped_default
    assert parameter.get_default(ctx, call=False) is mapped_default
    assert calls == []

    value, source = parameter.consume_value(ctx, {})

    assert value == mapped_value
    assert source is ParameterSource.DEFAULT_MAP
    assert calls == ["map"]


def test_local_default_callable_is_lazy_and_called_once():
    calls = []

    def local_default():
        calls.append("default")
        return "computed"

    parameter = Parameter(["value"], default=local_default)
    ctx = make_context()

    assert parameter.get_default(ctx, call=False) is local_default
    assert calls == []

    value, source = parameter.consume_value(ctx, {})

    assert value == "computed"
    assert source is ParameterSource.DEFAULT
    assert calls == ["default"]


@pytest.mark.parametrize(
    ("opts", "expected_value", "expected_source"),
    [
        ({"value": "commandline"}, "commandline", ParameterSource.COMMANDLINE),
        ({}, "environment", ParameterSource.ENVIRONMENT),
    ],
)
def test_higher_precedence_sources_skip_lower_default_callables(
    monkeypatch, opts, expected_value, expected_source
):
    calls = []

    def mapped_default():
        calls.append("map")
        return "mapped"

    def local_default():
        calls.append("local")
        return "local"

    monkeypatch.setenv(ENV_VAR, "environment")
    parameter = Parameter(
        ["value"], envvar=ENV_VAR, default=local_default
    )
    ctx = make_context({"value": mapped_default})

    value, source = parameter.consume_value(ctx, opts)

    assert value == expected_value
    assert source is expected_source
    assert calls == []


def test_unset_default_map_entry_is_absent_and_uses_local_default():
    parameter = Parameter(["value"], default="fallback")
    ctx = make_context({"value": UNSET})

    assert not ctx._default_map_has("value")
    assert ctx.lookup_default("value") is None
    assert parameter.get_default(ctx) == "fallback"

    value, source = parameter.consume_value(ctx, {})

    assert value == "fallback"
    assert source is ParameterSource.DEFAULT


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (None, None, None),
        ("", "", None),
        ("", "from-second", "from-second"),
        ("from-first", "from-second", "from-first"),
        ("0", "from-second", "0"),
    ],
)
def test_environment_variables_use_first_nonempty_value(
    monkeypatch, first, second, expected
):
    for name, env_value in (
        (FIRST_ENV_VAR, first),
        (SECOND_ENV_VAR, second),
    ):
        if env_value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, env_value)

    parameter = Parameter(
        ["value"], envvar=(FIRST_ENV_VAR, SECOND_ENV_VAR)
    )
    ctx = make_context()

    assert parameter.resolve_envvar_value(ctx) == expected
    assert parameter.value_from_envvar(ctx) == expected


def test_empty_environment_value_falls_through_to_default_map(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "")
    parameter = Parameter(
        ["value"], envvar=ENV_VAR, default="local-fallback"
    )
    ctx = make_context({"value": "mapped"})

    assert parameter.resolve_envvar_value(ctx) is None
    value, source = parameter.consume_value(ctx, {})

    assert value == "mapped"
    assert source is ParameterSource.DEFAULT_MAP


@pytest.mark.parametrize(
    ("env_value", "default_map", "expected", "expected_source"),
    [
        (
            "env-a   env-b",
            {"pair": "map-a map-b"},
            ["env-a", "env-b"],
            ParameterSource.ENVIRONMENT,
        ),
        (
            None,
            {"pair": "map-a map-b"},
            ["map-a", "map-b"],
            ParameterSource.DEFAULT_MAP,
        ),
        (
            None,
            {"pair": ("map-a", "map-b")},
            ("map-a", "map-b"),
            ParameterSource.DEFAULT_MAP,
        ),
    ],
)
def test_multivalue_environment_and_default_map_strings_are_split(
    monkeypatch, env_value, default_map, expected, expected_source
):
    monkeypatch.delenv(ENV_VAR, raising=False)
    if env_value is not None:
        monkeypatch.setenv(ENV_VAR, env_value)

    parameter = Parameter(
        ["pair"],
        nargs=2,
        type=str,
        envvar=ENV_VAR,
        default=("default-a", "default-b"),
    )
    ctx = make_context(default_map)

    if env_value is None:
        assert parameter.value_from_envvar(ctx) is None
    else:
        assert parameter.value_from_envvar(ctx) == expected

    value, source = parameter.consume_value(ctx, {})

    assert value == expected
    assert source is expected_source
