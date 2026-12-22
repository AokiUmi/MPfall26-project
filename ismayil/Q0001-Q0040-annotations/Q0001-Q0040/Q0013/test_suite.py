import os
import pathlib

import click
import click.types
import pytest
from click.testing import CliRunner

from click.types import Path as ClickPath


@pytest.fixture
def existing_file(tmp_path):
    path = tmp_path / "payload.txt"
    path.write_text("payload", encoding="utf-8")
    return path


def make_node(tmp_path, kind):
    path = tmp_path / f"{kind}-node"
    if kind == "file":
        path.write_text("data", encoding="utf-8")
    else:
        path.mkdir()
    return path


@pytest.mark.parametrize(
    ("options", "kind"),
    [
        ({}, "file"),
        ({}, "directory"),
        ({"file_okay": False}, "directory"),
        ({"dir_okay": False}, "file"),
    ],
    ids=["default-file", "default-directory", "directory-only", "file-only"],
)
def test_accepts_existing_allowed_node_types(tmp_path, options, kind):
    path = make_node(tmp_path, kind)
    value = os.fspath(path)

    result = ClickPath(exists=True, **options).convert(value, None, None)

    assert result == value


@pytest.mark.parametrize(
    ("kind", "options", "expected_name", "expected_reason"),
    [
        ("file", {"file_okay": False}, "Directory", "is a file."),
        ("directory", {"dir_okay": False}, "File", "is a directory."),
    ],
    ids=["file-not-allowed", "directory-not-allowed"],
)
def test_rejects_disallowed_node_types_before_access_checks(
    tmp_path, monkeypatch, kind, options, expected_name, expected_reason
):
    path = make_node(tmp_path, kind)
    value = os.fspath(path)
    param = click.Option(["--target"])
    ctx = click.Context(click.Command("demo"))

    def unexpected_access(*args):
        raise AssertionError("access checks must not run after a type failure")

    monkeypatch.setattr(click.types.os, "access", unexpected_access)

    with pytest.raises(click.BadParameter) as caught:
        ClickPath(**options).convert(value, param, ctx)

    assert caught.value.message == f"{expected_name} {value!r} {expected_reason}"
    assert caught.value.param is param
    assert caught.value.ctx is ctx


def test_missing_path_returns_early_when_existence_is_not_required(
    tmp_path, monkeypatch
):
    value = tmp_path / "missing"

    def unexpected_access(*args):
        raise AssertionError("missing paths must bypass permission checks")

    monkeypatch.setattr(click.types.os, "access", unexpected_access)
    converter = ClickPath(
        file_okay=False,
        dir_okay=False,
        writable=True,
        executable=True,
        path_type=pathlib.Path,
    )

    assert converter.convert(value, None, None) is value


@pytest.mark.parametrize(
    ("options", "expected_name"),
    [
        ({}, "Path"),
        ({"dir_okay": False}, "File"),
        ({"file_okay": False}, "Directory"),
        ({"file_okay": False, "dir_okay": False}, "Path"),
    ],
    ids=["path", "file", "directory", "neither-kind"],
)
def test_missing_path_fails_when_existence_is_required(
    tmp_path, options, expected_name
):
    value = os.fspath(tmp_path / "absent")

    with pytest.raises(click.BadParameter) as caught:
        ClickPath(exists=True, **options).convert(value, None, None)

    assert caught.value.message == (
        f"{expected_name} {value!r} does not exist."
    )


@pytest.mark.parametrize(
    ("options", "denied_mode", "expected_reason"),
    [
        ({"readable": True}, os.R_OK, "is not readable."),
        (
            {"readable": False, "writable": True},
            os.W_OK,
            "is not writable.",
        ),
        (
            {"readable": False, "executable": True},
            os.X_OK,
            "is not executable.",
        ),
    ],
    ids=["readable", "writable", "executable"],
)
def test_permission_denial_produces_specific_error(
    existing_file, monkeypatch, options, denied_mode, expected_reason
):
    value = os.fspath(existing_file)
    access_calls = []

    def fake_access(path, mode):
        access_calls.append((path, mode))
        return mode != denied_mode

    monkeypatch.setattr(click.types.os, "access", fake_access)

    with pytest.raises(click.BadParameter) as caught:
        ClickPath(exists=True, **options).convert(value, None, None)

    assert caught.value.message == f"Path {value!r} {expected_reason}"
    assert access_calls == [(value, denied_mode)]


def test_resolved_path_is_used_except_for_executable_access_check(
    existing_file, monkeypatch
):
    monkeypatch.chdir(existing_file.parent)
    resolved = os.path.realpath(existing_file)
    access_calls = []

    def fake_access(path, mode):
        access_calls.append((path, mode))
        return True

    monkeypatch.setattr(click.types.os, "access", fake_access)
    converter = ClickPath(
        exists=True,
        resolve_path=True,
        readable=True,
        writable=True,
        executable=True,
    )

    result = converter.convert(existing_file.name, None, None)

    assert result == resolved
    assert access_calls == [
        (resolved, os.R_OK),
        (resolved, os.W_OK),
        (existing_file.name, os.X_OK),
    ]


def test_disabled_permission_flags_do_not_call_access(existing_file, monkeypatch):
    value = os.fspath(existing_file)

    def unexpected_access(*args):
        raise AssertionError("disabled permission checks must not call os.access")

    monkeypatch.setattr(click.types.os, "access", unexpected_access)
    converter = ClickPath(
        exists=True,
        readable=False,
        writable=False,
        executable=False,
    )

    assert converter.convert(value, None, None) == value


def test_resolve_path_applies_to_missing_result_but_not_error_filename(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    value = "missing-dir/../absent.txt"
    resolved = os.path.realpath(value)

    assert ClickPath(resolve_path=True).convert(value, None, None) == resolved

    with pytest.raises(click.BadParameter) as caught:
        ClickPath(resolve_path=True, exists=True).convert(value, None, None)

    assert caught.value.message == f"Path {value!r} does not exist."


@pytest.mark.parametrize(
    "path_type",
    [None, str, bytes, pathlib.Path],
    ids=["default", "str", "bytes", "pathlib"],
)
def test_coerces_path_result_to_requested_type(tmp_path, path_type):
    value = os.fspath(tmp_path / "missing")

    result = ClickPath(path_type=path_type).convert(value, None, None)

    if path_type is bytes:
        expected = os.fsencode(value)
    elif path_type is pathlib.Path:
        expected = pathlib.Path(value)
    else:
        expected = value

    assert result == expected
    assert type(result) is type(expected)


def test_bytes_value_is_decoded_for_string_path_type(tmp_path):
    value = os.fsencode(tmp_path / "missing")

    result = ClickPath(path_type=str).convert(value, None, None)

    assert result == os.fsdecode(value)
    assert isinstance(result, str)


@pytest.mark.parametrize("value", ["-", b"-"], ids=["text", "bytes"])
def test_allow_dash_bypasses_resolution_and_all_validation(
    tmp_path, monkeypatch, value
):
    monkeypatch.chdir(tmp_path)
    converter = ClickPath(
        exists=True,
        allow_dash=True,
        resolve_path=True,
        readable=True,
        writable=True,
        executable=True,
    )

    assert converter.convert(value, None, None) == value


@pytest.mark.parametrize(
    ("options", "expected_name"),
    [
        ({}, "Path"),
        ({"allow_dash": True, "file_okay": False}, "Directory"),
    ],
    ids=["dash-not-enabled", "files-not-allowed"],
)
def test_dash_is_not_special_without_both_required_settings(
    tmp_path, monkeypatch, options, expected_name
):
    monkeypatch.chdir(tmp_path)

    with pytest.raises(click.BadParameter) as caught:
        ClickPath(exists=True, **options).convert("-", None, None)

    assert caught.value.message == f"{expected_name} '-' does not exist."


def test_convert_runs_through_real_click_command(existing_file):
    converted_values = []

    @click.command()
    @click.option(
        "--target",
        type=ClickPath(
            exists=True,
            dir_okay=False,
            path_type=pathlib.Path,
        ),
    )
    def command(target):
        converted_values.append(target)
        click.echo(target.name)

    runner = CliRunner()
    success = runner.invoke(command, ["--target", os.fspath(existing_file)])

    assert success.exit_code == 0, success.output
    assert success.output == "payload.txt\n"
    assert converted_values == [existing_file]

    directory = existing_file.parent / "folder"
    directory.mkdir()
    directory_value = os.fspath(directory)
    failure = runner.invoke(command, ["--target", directory_value])

    assert failure.exit_code == 2
    assert "Invalid value for '--target'" in failure.output
    assert f"File {directory_value!r} is a directory." in failure.output
