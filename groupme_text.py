"""
Splits a long bot message into GroupMe-sized pieces without cutting words.

GroupMe rejects (or cuts) bot messages over 1000 characters. Instead of slicing every 990
characters (which split the 11 Dec recap in the middle of "objective"), the text is cut at
the best place that fits: a blank line between blocks first, then a line break, then a space.
Only a single word longer than the limit is cut by force.
"""

LIMIT = 990


def _pack(parts, sep, limit):
    """Joins parts with sep into pieces of at most `limit` characters (a part longer than
    `limit` is returned alone, for the caller to split further)."""
    out, cur = [], None
    for p in parts:
        if cur is None:
            cur = p
        elif len(cur) + len(sep) + len(p) <= limit:
            cur += sep + p
        else:
            out.append(cur)
            cur = p
    if cur is not None:
        out.append(cur)
    return out


def split_message(text, limit=LIMIT):
    """[pieces] of at most `limit` characters, cut at blank lines, then lines, then spaces.
    An empty text gives [''] (the old loop also posted one empty message)."""
    text = (text or "").strip("\n")
    if len(text) <= limit:
        return [text]
    out = []
    for block in _pack(text.split("\n\n"), "\n\n", limit):
        if len(block) <= limit:
            out.append(block)
            continue
        for line in _pack(block.split("\n"), "\n", limit):
            if len(line) <= limit:
                out.append(line)
                continue
            for words in _pack(line.split(" "), " ", limit):
                out += [words[i:i + limit] for i in range(0, len(words), limit)]
    return [p.strip("\n") for p in out if p.strip()] or [""]
