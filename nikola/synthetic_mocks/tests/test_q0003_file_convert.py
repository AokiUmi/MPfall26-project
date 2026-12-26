import io
import sys
from unittest.mock import patch

import pytest
from click.core import Command, Context
from click.types import File


class TrackingStdout(io.TextIOWrapper):
    def __init__(self, raw):
        self.flush_calls = 0
        super().__init__(raw, encoding="utf-8", errors="strict")

    def flush(self):
        self.flush_calls += 1
        return super().flush()


@pytest.fixture
def stdout(monkeypatch):
    with TrackingStdout(io.BytesIO()) as stream:
        with monkeypatch.context() as patches:
            patches.setattr(sys, "stdout", stream)
            yield stream


def assert_dash_selects_stdout(stdout):
    with Context(Command("stdout")) as ctx:
        stream = File("w", encoding="utf-8", errors="strict", lazy=False).convert(
            "-", None, ctx
        )
        assert stream is stdout


def test_stdout_selection_baseline(stdout):
    assert_dash_selects_stdout(stdout)


def test_stdout_selection_direct_patch(stdout):
    with patch.object(File, "convert", return_value=stdout):
        assert_dash_selects_stdout(stdout)


def test_stdout_selection_stream_patch(stdout):
    with patch("click.types.open_stream", return_value=(stdout, False)):
        assert_dash_selects_stdout(stdout)


def assert_stdout_flushes_on_context_exit(stdout):
    with Context(Command("stdout")) as ctx:
        stream = File("w", encoding="utf-8", errors="strict", lazy=False).convert(
            "-", None, ctx
        )
        stream.write("standard output")
        flushes_before_close = stdout.flush_calls

    assert stdout.flush_calls == flushes_before_close + 1
    assert not stdout.closed


def test_stdout_cleanup_baseline(stdout):
    assert_stdout_flushes_on_context_exit(stdout)


def test_stdout_cleanup_with_controlled_stream(stdout):
    with patch("click.types.open_stream", return_value=(stdout, False)):
        assert_stdout_flushes_on_context_exit(stdout)


@pytest.mark.parametrize("attribute", ["resolve_lazy_flag", "convert"])
def test_stdout_selection_with_configured_replacement(stdout, attribute):
    replacement_value = False if attribute == "resolve_lazy_flag" else stdout
    with patch.object(File, attribute, return_value=replacement_value):
        assert_dash_selects_stdout(stdout)
