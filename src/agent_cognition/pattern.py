"""Turns the regular expression of a JSON Schema into one of Python's with the same meaning.

JSON Schema uses JavaScript's expressions, and some signs mean something else there.  What has no sure counterpart is
refused, because a pattern that is read wrongly lets bad data pass.
"""

import re
from functools import lru_cache

SPACES = r"\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
CODE = r"\\x[0-9A-Fa-f]{2}|\\u(?![Dd][89A-Fa-f])[0-9A-Fa-f]{4}|\\[dDwWtnrvf]|\\[^0-9A-Za-z]"
SIGN = re.compile(
    rf"(?P<same>{CODE}|\\[bB]|\((?!\?)|\(\?(?:[:=!]|<[=!])|[)|^]|(?:[*+?]|\{{\d+(?:,\d*)?\}})\??(?![*+?{{]))"
    r"|(?P<end>\$)|(?P<any>\.)|(?P<space>\\s)|(?P<other>\\S)"
    rf"|\[(?P<not>\^?)(?P<set>(?:{CODE}|\\s|[^\]\\\[])+)\]"
    r"|(?P<plain>[^\\()\[\]{}|^$.*+?])",
    re.DOTALL,
)


@lru_cache
def compiled(text: str) -> re.Pattern[str]:
    """Raises ValueError if the pattern is wrong, or uses what this can't turn into Python's."""
    done, place = [], 0
    while place < len(text):
        sign = SIGN.match(text, place)
        if not sign:
            raise ValueError(f"the pattern {text!r} can't be read from {text[place:]!r} on")
        place = sign.end()
        match sign.lastgroup:
            case "end":
                done.append(r"\Z")  # Python's own $ lets a line end follow
            case "any":
                done.append(r"[^\n\r\u2028\u2029]")
            case "space":
                done.append(f"[{SPACES}]")
            case "other":
                done.append(f"[^{SPACES}]")
            case "set":
                done.append(f"[{sign['not']}{_inside(text, sign['set'])}]")
            case _:
                done.append(sign[0])
    try:
        return re.compile("".join(done), re.ASCII)
    except (re.error, OverflowError, RecursionError) as error:
        raise ValueError(f"the pattern {text!r} can't be read: {error}") from None


def _inside(text: str, held: str) -> str:
    """What a set holds, with \\s written out.

    Beside a hyphen it would make a range, as it does not in JavaScript."""
    signs = re.findall(r"\\.|.", held, re.DOTALL)
    for place, sign in enumerate(signs):
        if sign == r"\s" and ("-" in signs[place + 1 : -1][:1] or "-" in signs[1:place][-1:]):
            raise ValueError(f"the pattern {text!r} has \\s beside a hyphen, which can't be read with certainty")
    return "".join(SPACES if sign == r"\s" else sign for sign in signs)
