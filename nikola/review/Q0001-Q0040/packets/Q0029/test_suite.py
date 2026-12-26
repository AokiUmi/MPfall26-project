import pytest

from click._compat import term_len
from click._textwrap import TextWrapper
from click.formatting import wrap_text


@pytest.mark.parametrize(
    ("text", "width", "expected"),
    [
        ("", 20, ""),
        ("short text", 20, "short text"),
        ("one two", 7, "one two"),
        ("one two three", 11, "one two\nthree"),
        ("abcdefgh", 3, "abc\ndef\ngh"),
        ("a\tb", 20, "a       b"),
        ("one  two", 20, "one  two"),
        ("one\ntwo", 20, "one\ntwo"),
    ],
)
def test_wrap_text_single_paragraph(text, width, expected):
    assert wrap_text(text, width=width) == expected


def test_wrap_text_uses_initial_and_subsequent_indents():
    assert wrap_text(
        "alpha beta gamma",
        width=12,
        initial_indent="> ",
        subsequent_indent="  ",
    ) == "> alpha beta\n  gamma"


@pytest.mark.parametrize("text", ["", "\n", "\n\n"])
def test_preserve_paragraphs_discards_empty_input(text):
    assert wrap_text(text, preserve_paragraphs=True) == ""


def test_preserve_paragraphs_discards_blank_lines_around_content():
    assert wrap_text("\n\nalpha\n\n\n", preserve_paragraphs=True) == "alpha"


@pytest.mark.parametrize("separator", ["\n\n", "\n\n\n", "\n\n\n\n"])
def test_preserve_paragraphs_joins_lines_and_normalizes_separators(separator):
    text = f"alpha\nbeta{separator}gamma\ndelta"

    assert wrap_text(text, preserve_paragraphs=True) == (
        "alpha beta\n\ngamma delta"
    )


def test_paragraph_indentation_is_independent_and_wrapped():
    text = "  alpha beta gamma\n\n    delta epsilon"

    assert wrap_text(text, width=12, preserve_paragraphs=True) == (
        "  alpha beta\n"
        "  gamma\n"
        "\n"
        "    delta\n"
        "    epsilon"
    )


def test_preserve_paragraphs_honors_raw_blocks():
    text = "\b\n  keep  this\n    exactly\n\nnormal text"

    assert wrap_text(text, preserve_paragraphs=True) == (
        "  keep  this\n"
        "    exactly\n"
        "\n"
        "normal text"
    )


def test_raw_paragraphs_apply_indents_without_rewrapping():
    result = wrap_text(
        "\b\nalpha beta gamma\n  second  line",
        width=8,
        initial_indent="> ",
        subsequent_indent="| ",
        preserve_paragraphs=True,
    )

    assert result == "> alpha beta gamma\n|   second  line"


def test_ansi_sequences_in_text_do_not_consume_width():
    red = "\x1b[31m"
    reset = "\x1b[0m"

    result = wrap_text(f"{red}alpha{reset} beta gamma", width=10)

    assert result == f"{red}alpha{reset} beta\ngamma"
    assert [term_len(line) for line in result.splitlines()] == [10, 5]


def test_ansi_sequences_in_indents_do_not_consume_width():
    red = "\x1b[31m"
    blue = "\x1b[34m"
    reset = "\x1b[0m"
    initial = f"{red}>{reset} "
    subsequent = f"{blue}.{reset} "

    result = wrap_text(
        "alpha beta gamma",
        width=12,
        initial_indent=initial,
        subsequent_indent=subsequent,
    )

    assert result == f"{initial}alpha beta\n{subsequent}gamma"
    assert [term_len(line) for line in result.splitlines()] == [12, 7]


@pytest.mark.parametrize("width", [0, -5])
def test_wrap_text_rejects_non_positive_width(width):
    with pytest.raises(ValueError, match=r"invalid width .* \(must be > 0\)"):
        wrap_text("text", width=width)


def test_extra_indent_is_scoped_and_indent_only_preserves_lines():
    wrapper = TextWrapper(40, initial_indent="> ", subsequent_indent="| ")

    with wrapper.extra_indent("  "):
        assert wrapper.indent_only("first\nsecond") == ">   first\n|   second"

    assert wrapper.initial_indent == "> "
    assert wrapper.subsequent_indent == "| "


def test_extra_indent_restores_state_after_an_exception():
    wrapper = TextWrapper(40, initial_indent="> ", subsequent_indent="| ")

    with pytest.raises(RuntimeError, match="boom"):
        with wrapper.extra_indent("  "):
            raise RuntimeError("boom")

    assert wrapper.initial_indent == "> "
    assert wrapper.subsequent_indent == "| "


def test_text_wrapper_can_leave_long_words_unbroken():
    wrapper = TextWrapper(4, break_long_words=False)

    assert wrapper.fill("abc defgh") == "abc\ndefgh"
