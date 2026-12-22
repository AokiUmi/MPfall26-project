import os
import pathlib

import click
import click.types as click_types
import pytest
from click.exceptions import BadParameter
from click.types import Path as ClickPath


@pytest.fixture
def existing_file(tmp_path):
    path = tmp_path / "payload.txt"
    path.write_text("payload", encoding="utf-8")
    return path


def test_missing_path_short_circuits_unless_exists_is_required(tmp_path, monkeypatch):
    value = str(tmp_path / "missing")
    access_calls = []

    def deny_access(path, mode):
        access_calls.append((path, mode))
        return False

    monkeypatch.setattr(click_types.os, "access", deny_access)

    path_type = ClickPath(
        exists=False,
        file_okay=False,
        dir_okay=False,
        readable=True,
        writable=True,
        executable=True,
    )
    assert path_type.convert(value, None, None) == value
    assert access_calls == []

    param = click.Option(["--path"])
    ctx = click.Context(click.Command("example"))
    with pytest.raises(BadParameter) as exc_info:
        ClickPath(exists=True).convert(value, param, ctx)

    error = exc_info.value
    assert error.message == f"Path {value!r} does not exist."
    assert error.param is param
    assert error.ctx is ctx
    assert access_calls == []


@pytest.mark.parametrize(
    ("kwargs", "target_kind", "message_template"),
    [
        (
            {"file_okay": False},
            "file",
            "Directory {value!r} is a file.",
        ),
        (
            {"dir_okay": False},
            "directory",
            "File {value!r} is a directory.",
        ),
        (
            {"file_okay": False, "dir_okay": False},
            "file",
            "Path {value!r} is a file.",
        ),
        (
            {"file_okay": False, "dir_okay": False},
            "directory",
            "Path {value!r} is a directory.",
        ),
    ],
)
def test_file_and_directory_restrictions(
    tmp_path, kwargs, target_kind, message_template
):
    target = tmp_path / "target"
    if target_kind == "file":
        target.write_text("data", encoding="utf-8")
    else:
        target.mkdir()

    value = str(target)
    with pytest.raises(BadParameter) as exc_info:
        ClickPath(**kwargs).convert(value, None, None)

    assert exc_info.value.message == message_template.format(value=value)


@pytest.mark.parametrize(
    ("kwargs", "target_kind"),
    [
        ({"file_okay": False}, "directory"),
        ({"dir_okay": False}, "file"),
    ],
)
def test_allowed_path_kind_is_returned_unchanged(tmp_path, kwargs, target_kind):
    target = tmp_path / "accepted"
    if target_kind == "file":
        target.write_text("data", encoding="utf-8")
    else:
        target.mkdir()

    value = str(target)
    assert ClickPath(**kwargs).convert(value, None, None) == value


@pytest.mark.parametrize(
    ("denied_mode", "expected_modes", "detail"),
    [
        (os.R_OK, [os.R_OK], "is not readable."),
        (os.W_OK, [os.R_OK, os.W_OK], "is not writable."),
        (
            os.X_OK,
            [os.R_OK, os.W_OK, os.X_OK],
            "is not executable.",
        ),
    ],
)
def test_access_denial_produces_specific_error_and_stops_checks(
    existing_file, monkeypatch, denied_mode, expected_modes, detail
):
    value = str(existing_file)
    access_calls = []

    def fake_access(path, mode):
        access_calls.append((path, mode))
        return mode != denied_mode

    monkeypatch.setattr(click_types.os, "access", fake_access)

    path_type = ClickPath(readable=True, writable=True, executable=True)
    with pytest.raises(BadParameter) as exc_info:
        path_type.convert(value, None, None)

    assert exc_info.value.message == f"Path {value!r} {detail}"
    assert access_calls == [(value, mode) for mode in expected_modes]


@pytest.mark.parametrize(
    ("kwargs", "expected_modes"),
    [
        (
            {"readable": False, "writable": False, "executable": False},
            [],
        ),
        (
            {"readable": True, "writable": False, "executable": False},
            [os.R_OK],
        ),
        (
            {"readable": False, "writable": True, "executable": False},
            [os.W_OK],
        ),
        (
            {"readable": False, "writable": False, "executable": True},
            [os.X_OK],
        ),
        (
            {"readable": True, "writable": True, "executable": True},
            [os.R_OK, os.W_OK, os.X_OK],
        ),
    ],
)
def test_access_flags_control_checks_and_successful_result(
    existing_file, monkeypatch, kwargs, expected_modes
):
    value = str(existing_file)
    access_calls = []

    def allow_access(path, mode):
        access_calls.append((path, mode))
        return True

    monkeypatch.setattr(click_types.os, "access", allow_access)

    assert ClickPath(**kwargs).convert(value, None, None) == value
    assert access_calls == [(value, mode) for mode in expected_modes]


def test_resolve_path_interacts_with_access_checks(tmp_path, monkeypatch):
    target = tmp_path / "program"
    target.write_text("#!/bin/sh\n", encoding="utf-8")
    value = str(tmp_path / "unused" / ".." / "program")
    resolved = os.path.realpath(value)
    assert resolved != value

    access_calls = []

    def allow_access(path, mode):
        access_calls.append((path, mode))
        return True

    monkeypatch.setattr(click_types.os, "access", allow_access)

    result = ClickPath(
        resolve_path=True, readable=True, writable=True, executable=True
    ).convert(value, None, None)

    assert result == resolved
    assert access_calls == [
        (resolved, os.R_OK),
        (resolved, os.W_OK),
        (value, os.X_OK),
    ]


@pytest.mark.parametrize(
    ("value", "result_type", "expected"),
    [
        ("-", None, "-"),
        (b"-", bytes, b"-"),
        ("-", bytes, b"-"),
        (b"-", str, "-"),
    ],
)
def test_allowed_dash_bypasses_all_path_validation(
    monkeypatch, value, result_type, expected
):
    def unexpected_call(*args, **kwargs):
        raise AssertionError("dash must not trigger filesystem validation")

    monkeypatch.setattr(click_types.os, "stat", unexpected_call)
    monkeypatch.setattr(click_types.os, "access", unexpected_call)

    path_type = ClickPath(
        allow_dash=True,
        exists=True,
        resolve_path=True,
        readable=True,
        writable=True,
        executable=True,
        path_type=result_type,
    )
    assert path_type.convert(value, None, None) == expected


@pytest.mark.parametrize(
    ("kwargs", "name"),
    [
        ({"allow_dash": False}, "Path"),
        ({"allow_dash": True, "file_okay": False}, "Directory"),
    ],
)
def test_dash_is_not_special_without_required_flags(
    tmp_path, monkeypatch, kwargs, name
):
    monkeypatch.chdir(tmp_path)

    with pytest.raises(BadParameter) as exc_info:
        ClickPath(exists=True, **kwargs).convert("-", None, None)

    assert exc_info.value.message == f"{name} '-' does not exist."


def test_successful_paths_use_declared_result_type(existing_file):
    value = str(existing_file)

    assert ClickPath(path_type=bytes).convert(value, None, None) == os.fsencode(
        value
    )
    assert ClickPath(path_type=pathlib.Path).convert(
        value, None, None
    ) == existing_file
    assert ClickPath(path_type=str).convert(
        os.fsencode(value), None, None
    ) == value
    assert (
        ClickPath(path_type=pathlib.Path).convert(existing_file, None, None)
        is existing_file
    )


def test_missing_resolved_path_uses_declared_result_type(tmp_path):
    value = str(tmp_path / "unused" / ".." / "absent")
    expected = pathlib.Path(os.path.realpath(value))

    result = ClickPath(
        resolve_path=True, path_type=pathlib.Path
    ).convert(value, None, None)

    assert result == expected
