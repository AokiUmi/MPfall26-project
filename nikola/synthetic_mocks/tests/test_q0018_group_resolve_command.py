from unittest.mock import patch

import pytest
from click import Command, Context, Group


def assert_command_is_resolved(child):
    group = Group("root", commands={child.name: child})
    context = Context(group)
    assert group.resolve_command(context, ["show", "tail"]) == ("show", child, ["tail"])


def test_resolve_registered_command_baseline():
    assert_command_is_resolved(Command("show"))


def test_resolve_registered_command_direct_patch():
    child = Command("show")
    with patch("click.core.Group.resolve_command", return_value=("show", child, ["tail"])):
        assert_command_is_resolved(child)


def test_resolve_registered_command_helper_patch(monkeypatch):
    child = Command("show")
    monkeypatch.setattr(Group, "get_command", lambda self, ctx, name: child)
    assert_command_is_resolved(child)


@pytest.mark.parametrize("scope", ["remaining-arguments", "registry-lookup"])
def test_resolve_arguments_or_lookup_with_controlled_command(scope):
    child = Command("show")
    group = Group("root", commands={"show": child})
    context = Context(group)

    with patch.object(Group, "get_command", return_value=child):
        _, resolved, remaining = group.resolve_command(context, ["show", "tail"])

    if scope == "remaining-arguments":
        assert remaining == ["tail"]
    else:
        assert resolved is child
