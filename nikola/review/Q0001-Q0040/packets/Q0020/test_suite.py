import pytest

from click._compat import term_len
from click._textwrap import TextWrapper
from click.formatting import wrap_text


@pytest.mark.parametrize(
    ("text", "width", "expected"),
    [
        ("", 20, ""),
        ("short text", 20, "short text"),
        ("one two three four", 10, "one two\nthree four"),
        ("extraordinary", 5, "extra\nordin\nary"),
        ("a\tb", 20, "a       b"),
        ("one\ntwo", 20, "one\ntwo"),
    ],
)
def test_wrap_text_basic_behavior(text, width, expected):
    assert wrap_text(text, width=width) == expected


def test_wrap_text_applies_initial_and_subsequent_indents():
    result = wrap_text(
        "one two three four",
        width=12,
        initial_indent="> ",
        subsequent_indent="  ",
    )

    assert result == "> one two\n  three four"
    assert [term_len(line) for line in result.splitlines()] == [9, 12]


@pytest.mark.parametrize("width", [0, -3])
def test_wrap_text_rejects_non_positive_width(width):
    with pytest.raises(ValueError) as exc_info:
        wrap_text("text", width=width)

    assert str(exc_info.value) == f"invalid width {width!r} (must be > 0)"


@pytest.mark.parametrize(
    ("text", "width", "initial_indent", "subsequent_indent", "expected"),
    [
        (
            "\x1b[31mred\x1b[0m green blue",
            9,
            "",
            "",
            "\x1b[31mred\x1b[0m green\nblue",
        ),
        (
            "red green blue",
            11,
            "\x1b[31m> \x1b[0m",
            "\x1b[34m| \x1b[0m",
            "\x1b[31m> \x1b[0mred green\n\x1b[34m| \x1b[0mblue",
        ),
    ],
)
def test_wrap_text_measures_ansi_text_and_indents_by_visible_width(
    text, width, initial_indent, subsequent_indent, expected
):
    result = wrap_text(
        text,
        width=width,
        initial_indent=initial_indent,
        subsequent_indent=subsequent_indent,
    )

    assert result == expected
    assert all(term_len(line) <= width for line in result.splitlines())


def test_preserve_paragraphs_folds_lines_and_normalizes_blank_separators():
    text = "one two\nthree\n\n\nfour five"

    assert wrap_text(text, width=10, preserve_paragraphs=True) == (
        "one two\nthree\n\nfour five"
    )


def test_preserve_paragraphs_keeps_marked_block_verbatim():
    text = (
        "\b\n"
        "  keep   spacing\n"
        "    and indentation\n"
        "\n"
        "one two three"
    )

    assert wrap_text(text, width=10, preserve_paragraphs=True) == (
        "  keep   spacing\n"
        "    and indentation\n"
        "\n"
        "one two\n"
        "three"
    )


def test_paragraph_leading_indent_is_used_for_each_wrapped_line_only():
    text = "  one two three\n\nfour five"

    assert wrap_text(text, width=12, preserve_paragraphs=True) == (
        "  one two\n  three\n\nfour five"
    )


def test_extra_indent_and_indent_only_use_and_restore_both_prefixes():
    wrapper = TextWrapper(40, initial_indent="> ", subsequent_indent="| ")

    assert wrapper.indent_only("first\nsecond") == "> first\n| second"

    with wrapper.extra_indent("  "):
        assert wrapper.indent_only("first\nsecond") == (
            ">   first\n|   second"
        )

    assert wrapper.indent_only("first\nsecond") == "> first\n| second"


def test_text_wrapper_can_leave_long_words_unbroken():
    wrapper = TextWrapper(5, break_long_words=False)

    assert wrapper.fill("a extraordinary") == "a\nextraordinary"
