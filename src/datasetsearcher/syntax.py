"""How a provider's search box reads a query, and the one renderer that turns
a Term into the query strings that provider is sent.

A provider only declares its Syntax. Four presets cover every hub so far:

    LUCENE     quoted phrases, OR, trailing * on single words (Zenodo,
               DataCite, Dataverse, Europe PMC, OpenAlex, GitHub, ...);
               near="~{n}" where the site takes proximity phrases
    PHRASE     quoted phrases, no OR: one query per variant (figshare, Dryad)
    SUBSTRING  case-insensitive substring filter, no quoting, no OR (OSF)
    LOCAL      nothing is sent: the provider lists everything and the local
               matcher screens it (OpenNeuro)
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .terms import Term, Variants


@dataclass(frozen=True)
class Syntax:
    kind: str = "lucene"
    quote: str = '"'                  # phrase quote; "" = none
    quote_single: bool = True         # quote one-word terms too
    or_joiner: str | None = " OR "    # None: one query per variant
    wildcard: str | None = "*"        # None: no wildcard support
    wildcard_in_phrase: bool = False
    tokenized: bool = True            # "inner-speech" == "inner speech"
    substring: bool = False           # a shorter form already matches longer ones
    max_len: int = 900                # longest query string
    max_or: int = 40                  # most phrases ORed in one query
    near: str | None = None           # proximity suffix for a quoted phrase, e.g. "~{n}"

    def with_(self, **kw) -> "Syntax":
        return replace(self, **kw)


LUCENE = Syntax()
PHRASE = Syntax(kind="phrase", or_joiner=None, wildcard=None)
SUBSTRING = Syntax(kind="substring", quote="", or_joiner=None, wildcard=None,
                   tokenized=False, substring=True)
LOCAL = Syntax(kind="local", or_joiner=None, wildcard=None)


def _form(text: str, s: Syntax) -> str:
    multi = " " in text or "-" in text
    if "*" in text:
        if s.wildcard and (not multi or s.wildcard_in_phrase):
            text = text.replace("*", s.wildcard)
            return f"{s.quote}{text}{s.quote}" if multi and s.quote else text
        text = text.replace("*", "")
    if s.quote and (multi or s.quote_single):
        return f"{s.quote}{text}{s.quote}"
    return text


def forms(term: Term, s: Syntax, v: Variants = Variants()) -> list[str]:
    """The distinct strings this syntax needs for a term, before OR-joining."""
    if s.kind == "local" or not term.send:
        return []
    out = list(dict.fromkeys(_form(x, s) for x in term.literals(v, s.tokenized)))
    out = [x for x in out if x.strip(s.quote + " ")]
    if term.within and s.near and s.quote:  # "covert speech"~4: words may be apart
        out = [x + s.near.format(n=term.within) if x.endswith(s.quote) and " " in x else x for x in out]
    if s.substring:  # "speech" already matches "speeches": keep the shortest
        low = [x.lower() for x in out]
        out = [x for i, x in enumerate(out)
               if not any(j != i and low[j] in low[i] and low[j] != low[i] for j in range(len(out)))]
    return out


def render(term: Term, s: Syntax, v: Variants = Variants()) -> list[str]:
    """The query strings sent for one term: its variants, OR-joined in as few
    queries as max_len and max_or allow (one per variant without OR)."""
    fs = forms(term, s, v)
    if not s.or_joiner:
        return fs
    out, cur = [], []
    for f in fs:
        trial = s.or_joiner.join(cur + [f])
        if cur and (len(trial) > s.max_len or len(cur) >= s.max_or):
            out.append(s.or_joiner.join(cur))
            cur = [f]
        else:
            cur.append(f)
    if cur:
        out.append(s.or_joiner.join(cur))
    return out


def pack(terms: list[Term], s: Syntax, v: Variants = Variants()) -> list[tuple[list[Term], str]]:
    """The queries for a list of terms, each with the terms it covers. Where
    the syntax has OR, whole terms are ORed together up to max_or phrases and
    max_len characters, so a few long queries replace hundreds of short ones;
    a term too long for that gets its own queries, as render() gives them."""
    if not s.or_joiner:
        return [([t], q) for t in terms for q in render(t, s, v)]
    out, cur, parts = [], [], []

    def flush():
        if cur:
            out.append((list(cur), s.or_joiner.join(parts)))
            cur.clear()
            parts.clear()

    for t in terms:
        fs = forms(t, s, v)
        if not fs:
            continue
        if len(fs) > s.max_or or len(s.or_joiner.join(fs)) > s.max_len:
            out += [([t], q) for q in render(t, s, v)]
            continue
        if cur and (len(parts) + len(fs) > s.max_or
                    or len(s.or_joiner.join(parts + fs)) > s.max_len):
            flush()
        cur.append(t)
        parts.extend(fs)
    flush()
    return out
