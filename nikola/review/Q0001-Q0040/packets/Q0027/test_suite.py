import click
import pytest


def test_invoke_command_fills_casts_and_tracks_parameters():
    class CustomContext(click.Context):
        pass

    label_default_calls = []
    unused_default_calls = []

    def label_default():
        label_default_calls.append("called")
        return "generated-label"

    def unused_ratio_default():
        unused_default_calls.append("called")
        return 9.0

    child_contexts = []

    def callback(**kwargs):
        child_contexts.append(click.get_current_context())
        return dict(kwargs)

    child = click.Command(
        "child",
        params=[
            click.Option(["--count"], type=int, default="2"),
            click.Option(["--label"], default=label_default),
            click.Option(["--ratio"], type=float, default=unused_ratio_default),
            click.Argument(["item"], required=False, default="local-item"),
        ],
        callback=callback,
    )
    defaults = {"child": {"count": "4"}}
    inherited_obj = {"token": "object"}
    parent = CustomContext(
        click.Command("root"),
        info_name="root",
        obj=inherited_obj,
        default_map=defaults,
    )

    with parent:
        result = parent.invoke(child, item="given", ratio="2.5")
        assert click.get_current_context() is parent

    expected = {
        "count": 4,
        "label": "generated-label",
        "ratio": "2.5",
        "item": "given",
    }
    assert result == expected
    assert label_default_calls == ["called"]
    assert unused_default_calls == []

    child_ctx = child_contexts[0]
    assert type(child_ctx) is CustomContext
    assert child_ctx.parent is parent
    assert child_ctx.command is child
    assert child_ctx.info_name == "child"
    assert child_ctx.obj is inherited_obj
    assert child_ctx.default_map == defaults["child"]
    assert child_ctx.params == expected
    assert parent.params == {}


def test_invoke_plain_callable_uses_current_context_without_param_bookkeeping():
    ctx = click.Context(click.Command("worker"), info_name="worker")
    ctx.params["existing"] = "preserved"
    outer = click.Context(click.Command("outer"), info_name="outer")
    calls = []

    def callback(left, right, *, scale):
        calls.append((click.get_current_context(), left, right, scale))
        return (left + right) * scale

    with outer:
        assert ctx.invoke(callback, 2, 3, scale=4) == 20
        assert click.get_current_context() is outer

    assert calls == [(ctx, 2, 3, 4)]
    assert ctx.params == {"existing": "preserved"}


@pytest.mark.parametrize(
    ("extra_kwargs", "expected"),
    [
        ({}, {"value": None}),
        (
            {"secret": "manually-supplied"},
            {"value": None, "secret": "manually-supplied"},
        ),
    ],
)
def test_invoke_converts_unset_to_none_and_skips_unexposed_defaults(
    extra_kwargs, expected
):
    hidden_default_calls = []
    active_contexts = []

    def hidden_default():
        hidden_default_calls.append("called")
        return "hidden-default"

    def callback(**kwargs):
        active_contexts.append(click.get_current_context())
        return dict(kwargs)

    command = click.Command(
        "child",
        params=[
            click.Argument(["value"], required=False),
            click.Option(
                ["--secret"], default=hidden_default, expose_value=False
            ),
        ],
        callback=callback,
    )
    parent = click.Context(click.Command("root"), info_name="root")

    assert parent.invoke(command, **extra_kwargs) == expected
    assert hidden_default_calls == []
    assert active_contexts[0].params == expected
    assert parent.params == {}


@pytest.mark.parametrize(
    ("default_map", "expected"),
    [
        ({}, "local"),
        ({"value": "mapped"}, "mapped"),
        ({"value": None}, None),
        ({"value": 0}, 0),
        ({"value": False}, False),
    ],
)
def test_parameter_get_default_honors_default_map_precedence(
    default_map, expected
):
    parameter = click.Parameter(["value"], default="local")
    ctx = click.Context(click.Command("root"), default_map=default_map)

    assert parameter.get_default(ctx) == expected


def test_parameter_get_default_controls_callable_evaluation():
    calls = []

    def factory():
        calls.append("called")
        return "generated"

    parameter = click.Parameter(["value"], default=factory)
    ctx = click.Context(click.Command("root"))

    assert parameter.get_default(ctx, call=False) is factory
    assert calls == []
    assert parameter.get_default(ctx) == "generated"
    assert calls == ["called"]


def test_default_map_callable_is_evaluated_only_when_requested():
    calls = []

    def factory():
        calls.append("called")
        return "from-map"

    parameter = click.Parameter(["value"], default="local")
    ctx = click.Context(
        click.Command("root"), default_map={"value": factory}
    )

    assert parameter.get_default(ctx, call=False) is factory
    assert calls == []
    assert parameter.get_default(ctx) == "from-map"
    assert calls == ["called"]


def test_forward_reuses_tracked_kwargs_across_nested_invocations():
    contexts = {}

    def inner_callback(count, label, own):
        contexts["inner"] = click.get_current_context()
        return {"count": count, "label": label, "own": own}

    inner = click.Command(
        "inner",
        params=[
            click.Option(["--count"], type=int, default=100),
            click.Option(["--label"], default="inner-label"),
            click.Option(["--own"], default="inner-own"),
        ],
        callback=inner_callback,
    )

    def outer_callback(count, label):
        outer_ctx = click.get_current_context()
        contexts["outer"] = outer_ctx
        return outer_ctx.forward(inner, own="explicit")

    outer = click.Command(
        "outer",
        params=[
            click.Option(["--count"], type=int, default="2"),
            click.Option(["--label"], default="outer-label"),
        ],
        callback=outer_callback,
    )
    root = click.Context(
        click.Command("root"),
        info_name="root",
        default_map={"outer": {"count": "7"}},
    )

    with root:
        result = root.invoke(outer)
        assert click.get_current_context() is root

    assert result == {
        "count": 7,
        "label": "outer-label",
        "own": "explicit",
    }
    outer_ctx = contexts["outer"]
    inner_ctx = contexts["inner"]
    assert outer_ctx.parent is root
    assert inner_ctx.parent is outer_ctx
    assert outer_ctx.params == {"count": 7, "label": "outer-label"}
    assert inner_ctx.params == result
    assert root.params == {}


def test_invoke_rejects_command_without_callback():
    parent = click.Context(click.Command("root"), info_name="root")

    with pytest.raises(TypeError, match="does not have a callback"):
        parent.invoke(click.Command("empty"))


def test_invoke_attaches_parent_context_to_usage_errors():
    def callback():
        raise click.UsageError("broken callback")

    command = click.Command("child", callback=callback)
    parent = click.Context(click.Command("root"), info_name="root")

    with pytest.raises(click.UsageError) as caught:
        parent.invoke(command)

    assert str(caught.value) == "broken callback"
    assert caught.value.ctx is parent
