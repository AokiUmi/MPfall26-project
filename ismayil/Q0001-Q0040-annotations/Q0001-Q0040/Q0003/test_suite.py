import errno
import io
import os
import sys

import click
import pytest
from click.testing import CliRunner
from click.utils import _LazyFile


class _TrackingStringIO(io.StringIO):
    def __init__(self, value=""):
        super().__init__(value)
        self.flush_calls = 0

    def flush(self):
        self.flush_calls += 1
        return super().flush()


class _TrackingTextStream(io.TextIOWrapper):
    def __init__(self, raw):
        self.flush_calls = 0
        super().__init__(raw, encoding="utf-8", errors="strict")

    def flush(self):
        self.flush_calls += 1
        return super().flush()


@pytest.mark.parametrize(
    ("mode", "filename", "lazy", "expected"),
    [
        ("r", "input.txt", None, False),
        ("w", "output.txt", None, True),
        ("a", "output.txt", None, False),
        ("x", "output.txt", None, False),
        ("w", "-", None, False),
        ("w", "output.txt", False, False),
        ("r", "-", True, True),
    ],
)
def test_resolve_lazy_flag_precedence(tmp_path, mode, filename, lazy, expected):
    value = "-" if filename == "-" else tmp_path / filename
    file_type = click.File(mode=mode, lazy=lazy)

    assert file_type.resolve_lazy_flag(value) is expected


def test_eager_read_opens_immediately_and_context_owns_closing(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("read me", encoding="utf-8")
    file_type = click.File("r", encoding="utf-8", errors="strict")

    unmanaged = file_type.convert(source, None, None)
    try:
        assert not isinstance(unmanaged, _LazyFile)
        assert unmanaged.read() == "read me"
        assert not unmanaged.closed
    finally:
        unmanaged.close()

    assert unmanaged.closed

    with click.Context(click.Command("read")) as ctx:
        managed = file_type.convert(source, None, ctx)
        assert managed.encoding.lower() == "utf-8"
        assert managed.errors == "strict"
        assert managed.read() == "read me"
        assert not managed.closed

    assert managed.closed


@pytest.mark.parametrize(
    ("kwargs", "is_lazy", "exists_after_convert"),
    [
        pytest.param({"lazy": False}, False, True, id="eager"),
        pytest.param({}, True, False, id="default-lazy-write"),
    ],
)
def test_write_open_timing_and_context_close(
    tmp_path, kwargs, is_lazy, exists_after_convert
):
    destination = tmp_path / "output.txt"
    file_type = click.File("w", encoding="utf-8", **kwargs)

    with click.Context(click.Command("write")) as ctx:
        stream = file_type.convert(destination, None, ctx)
        assert isinstance(stream, _LazyFile) is is_lazy
        assert destination.exists() is exists_after_convert

        stream.write("written through convert")
        opened = stream.open() if is_lazy else stream
        assert destination.exists()
        assert not opened.closed

    assert opened.closed
    assert destination.read_text(encoding="utf-8") == "written through convert"


def test_lazy_read_defers_stream_open_and_is_closed_with_context(tmp_path):
    source = tmp_path / "lazy.txt"
    source.write_text("lazy contents", encoding="utf-8")

    with click.Context(click.Command("read")) as ctx:
        stream = click.File("r", encoding="utf-8", lazy=True).convert(
            source, None, ctx
        )
        assert isinstance(stream, _LazyFile)
        assert "unopened file" in repr(stream)
        assert str(source) in repr(stream)

        assert stream.read() == "lazy contents"
        opened = stream.open()
        assert stream.open() is opened
        assert not opened.closed

    assert opened.closed


def test_closing_an_unopened_lazy_output_does_not_create_it(tmp_path):
    destination = tmp_path / "never-opened.txt"

    with click.Context(click.Command("write")) as ctx:
        stream = click.File("w").convert(destination, None, ctx)
        assert isinstance(stream, _LazyFile)
        assert not destination.exists()

    assert not destination.exists()


def test_atomic_eager_write_replaces_destination_only_on_context_close(tmp_path):
    destination = tmp_path / "atomic.txt"
    destination.write_text("old contents", encoding="utf-8")

    with click.Context(click.Command("write")) as ctx:
        stream = click.File(
            "w", encoding="utf-8", lazy=False, atomic=True
        ).convert(destination, None, ctx)
        stream.write("new contents")

        assert destination.read_text(encoding="utf-8") == "old contents"
        assert not stream.closed

    assert stream.closed
    assert destination.read_text(encoding="utf-8") == "new contents"
    assert list(tmp_path.glob(".__atomic-write*")) == []


def test_file_like_values_bypass_opening_and_context_callbacks():
    stream = _TrackingStringIO("already open")

    with click.Context(click.Command("passthrough")) as ctx:
        converted = click.File().convert(stream, None, ctx)
        assert converted is stream
        assert converted.read() == "already open"

    assert not stream.closed
    assert stream.flush_calls == 0
    stream.close()


@pytest.mark.parametrize("lazy", [False, True], ids=["eager", "lazy"])
def test_standard_output_context_cleanup_does_not_close_stream(monkeypatch, lazy):
    raw = io.BytesIO()
    stdout = _TrackingTextStream(raw)
    monkeypatch.setattr(sys, "stdout", stdout)

    try:
        with click.Context(click.Command("stdout")) as ctx:
            converted = click.File(
                "w", encoding="utf-8", errors="strict", lazy=lazy
            ).convert("-", None, ctx)

            if lazy:
                assert isinstance(converted, _LazyFile)
                stream = converted.open()
            else:
                stream = converted

            assert stream is stdout
            stream.write("standard output")
            flushes_before_close = stdout.flush_calls
            assert not stdout.closed

        expected_flushes = flushes_before_close + (0 if lazy else 1)
        assert stdout.flush_calls == expected_flushes
        assert not stdout.closed

        stdout.flush()
        assert raw.getvalue() == b"standard output"
    finally:
        stdout.close()


def test_standard_input_is_flushed_but_not_closed(monkeypatch):
    stdin = _TrackingTextStream(io.BytesIO(b"standard input"))
    monkeypatch.setattr(sys, "stdin", stdin)

    try:
        with click.Context(click.Command("stdin")) as ctx:
            converted = click.File(
                "r", encoding="utf-8", errors="strict"
            ).convert("-", None, ctx)

            assert converted is stdin
            assert converted.read() == "standard input"
            flushes_before_close = stdin.flush_calls
            assert not stdin.closed

        assert stdin.flush_calls == flushes_before_close + 1
        assert not stdin.closed
    finally:
        stdin.close()


@pytest.mark.parametrize("lazy", [False, True], ids=["eager", "lazy"])
def test_open_errors_become_click_usage_errors(tmp_path, lazy):
    missing = tmp_path / "missing.txt"
    param = click.Option(["--input"])

    with click.Context(click.Command("read")) as ctx:
        with pytest.raises(click.UsageError) as caught:
            click.File("r", lazy=lazy).convert(missing, param, ctx)

    message = caught.value.message
    assert str(missing) in message
    assert os.strerror(errno.ENOENT) in message


def test_file_convert_in_real_command_workflow_closes_input(tmp_path):
    source = tmp_path / "command-input.txt"
    source.write_text("hello from click\n", encoding="utf-8")
    seen = []

    @click.command()
    @click.argument("source", type=click.File("r", encoding="utf-8"))
    def read_command(source):
        seen.append(source)
        click.echo(source.read(), nl=False)

    result = CliRunner().invoke(read_command, [str(source)])

    assert result.exit_code == 0, result.output
    assert result.output == "hello from click\n"
    assert len(seen) == 1
    assert seen[0].closed
