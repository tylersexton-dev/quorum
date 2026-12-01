from hypothesis import given
from hypothesis import strategies as st

from quorum.rag.line_numbers import MIN_RUN, longest_run, strip_line_numbers

PROSE = [
    "The use of the word should in Agency guidances means",
    "that something is suggested or recommended, but",
    "not required under section 505(o)(4) of the FD&C Act",
    "and 21 CFR 201.57 lists 3 elements in 12 months.",
]


def numbered(first: int, count: int) -> str:
    lines = [f"{first + offset} {PROSE[offset % len(PROSE)]}" for offset in range(count)]
    return "\n".join(lines)


def test_margin_line_numbers_are_removed_and_prose_numbers_stay() -> None:
    text = numbered(62, 40)
    cleaned = strip_line_numbers(text)
    assert "62 " not in cleaned
    assert "101 " not in cleaned
    assert cleaned.splitlines()[0] == PROSE[0]
    assert "21 CFR 201.57 lists 3 elements in 12 months." in cleaned
    assert "505(o)(4)" in cleaned


def test_blank_numbered_lines_run_together_are_removed() -> None:
    blanks = " ".join(str(value) for value in range(63, 63 + MIN_RUN))
    cleaned = strip_line_numbers(f"recommended, but {blanks} II. IMPLEMENTATION")
    assert cleaned == "recommended, but II. IMPLEMENTATION"


def test_numbering_that_restarts_on_each_page_is_removed_from_both_pages() -> None:
    pages = numbered(1, 30) + "\n\n" + numbered(1, 30)
    cleaned = strip_line_numbers(pages)
    assert [line for line in cleaned.splitlines() if line[:1].isdigit()] == []


def test_a_short_run_of_numbers_in_prose_is_left_alone() -> None:
    text = "Steps 1 2 3 4 5 apply to sections 6 7 and 8."
    assert strip_line_numbers(text) == text


def test_text_without_numbers_is_unchanged() -> None:
    assert strip_line_numbers("no numbers here") == "no numbers here"
    assert strip_line_numbers("") == ""


def test_longest_run_follows_reading_order() -> None:
    values = [5, 1, 2, 9, 3, 4]
    assert longest_run([(value, 10 * index) for index, value in enumerate(values)]) == [1, 2, 4, 5]
    assert longest_run([]) == []


def test_prose_numbers_next_to_line_numbers_are_kept() -> None:
    lines = [f"{n} and 21 CFR lists 3 items in 12 months" for n in range(1, 40)]
    cleaned = strip_line_numbers("\n".join(lines)).splitlines()
    assert set(cleaned) == {"and 21 CFR lists 3 items in 12 months"}


@given(st.text(alphabet=st.characters(categories=["L", "P", "Zs"]), max_size=200))
def test_text_without_digits_is_never_changed(text: str) -> None:
    assert strip_line_numbers(text) == text
