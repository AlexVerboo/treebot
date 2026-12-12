"""groupme_text.split_message: long bot messages are cut between blocks, never mid-word."""

from groupme_text import split_message


def test_short_text_is_one_piece():
    assert split_message("hello") == ["hello"]
    assert split_message("") == [""]


def test_cuts_at_blank_lines_first():
    a, b, c = "a" * 400, "b" * 400, "c" * 400
    assert split_message(f"{a}\n\n{b}\n\n{c}", limit=900) == [f"{a}\n\n{b}", c]


def test_a_long_block_is_cut_between_lines_then_words():
    lines = "\n".join(f"line {i} " + "x" * 50 for i in range(30))
    pieces = split_message(lines, limit=300)
    assert all(len(p) <= 300 for p in pieces)
    assert "\n".join(pieces) == lines
    words = " ".join(["objective"] * 200)
    pieces = split_message(words, limit=100)
    assert all(len(p) <= 100 and not p.startswith("ve") for p in pieces)
    assert " ".join(pieces) == words


def test_a_huge_word_is_cut_by_force():
    assert split_message("z" * 25, limit=10) == ["z" * 10, "z" * 10, "z" * 5]
