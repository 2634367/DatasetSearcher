"""Search terms: the one place spelling variants are generated.

A term such as "self-talk" is split into word slots. From the slots come

    literals(opts)   the strings a search engine is sent ("self talk",
                     "selftalk", "self talks", ...), rendered per provider
                     by syntax.render
    pattern()        one regex for the local re-check of every hit, tolerant
                     of case, separators, camelCase, plurals and -ise/-ize

so plural, separator, spelling and wildcard handling is written once and
tested once (tests/test_terms.py), not per provider.

The local check also accepts each word's family (silent -> silently,
articulate -> articulation, verbalize -> verbalization): forms made by
suffix rules and kept only if they are real English words (wordfreq). A
prefixed word ("subvocal") is also sent split ("sub vocal") when the rest
is a real word and the whole word is rare, so "internal" and "prediction"
are never split.

A `*` at the end of a word is a wildcard ("imagin*" = imagine, imagined,
imagining). Providers that cannot send it get the stem; the local check
still applies it.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from functools import lru_cache

from wordfreq import zipf_frequency

PREFIXES = ("sub", "pre", "non", "self", "intra", "inter")
_SPLIT = re.compile(r"[\s\-_]+")
_PREFIX = re.compile(rf"^({'|'.join(PREFIXES)})-?([a-z]{{3,}}\*?)$")
# Splitting a prefix off a word ("subvocal" -> "sub vocal") is only a
# pattern-side tolerance: as literals it would also make "sub ject".
_SOFT = ("",)
_CAMEL = re.compile(r"([a-z])([A-Z][a-z])")   # innerSpeech, not fMRI
SEP = r"[\s\-_/]*"
MAX_VARIANTS = 24


@dataclass(frozen=True)
class Variants:
    """Which variants to generate. Set per search in the search file."""
    plural: bool = True
    separators: bool = True
    spelling: bool = True
    wildcard: bool = False
    families: bool = True   # local check only: silently, articulation, ...

    @classmethod
    def from_dict(cls, d: dict | None) -> "Variants":
        d = d or {}
        unknown = set(d) - {"plural", "separators", "spelling", "wildcard", "families"}
        if unknown:
            raise ValueError(f"variants: unknown option(s) {sorted(unknown)}")
        return cls(**{k: bool(v) for k, v in d.items()})


def clean(term: str) -> str:
    """Lowercase, drop parenthetical notes and stray punctuation, squeeze spaces."""
    term = re.sub(r"\(.*?\)", " ", str(term).lower())
    term = term.replace("’", "'").strip(" ?\"¨")
    return re.sub(r"\s+", " ", term).strip()


def key(term: str) -> str:
    """Terms with the same key differ only by separators: they are one term."""
    return _SPLIT.sub("", clean(term))


def split_camel(text: str) -> str:
    """'innerSpeech' -> 'inner Speech', so BIDS task names match."""
    return _CAMEL.sub(r"\1 \2", text or "")


# ---------------------------------------------------------------- word forms

def plural_forms(w: str) -> list[str]:
    """The word and its plural (or singular, for a plural word)."""
    if w.endswith("*") or len(w) < 3 or not w.isalpha():
        return [w]
    if re.search(r"[^aeiou]y$", w):
        return [w, w[:-1] + "ies"]
    if w.endswith("ies"):
        return [w, w[:-3] + "y"]
    if re.search(r"(?:s|x|z|ch|sh)es$", w):
        return [w, w[:-2]]
    if w.endswith(("ss", "us", "is")):
        return [w]
    if w.endswith("s"):
        return [w, w[:-1]]
    if re.search(r"(?:x|z|ch|sh)$", w):
        return [w, w + "es"]
    if w.endswith("ing") and zipf(w + "s") < MIN_ZIPF:  # readings, but not speakings
        return [w]
    return [w, w + "s"]


_IZE = re.compile(r"(?<=[a-z]{3})i([sz])(?=e[ds]?$|ing$|ation)")
_YZE = re.compile(r"y([sz])(?=e[ds]?$|ing$)")


def spelling_forms(w: str) -> list[str]:
    """US and UK spellings: verbalize / verbalise, analyze / analyse."""
    out = [w]
    for rx, a, b in ((_IZE, "iz", "is"), (_YZE, "yz", "ys")):
        m = rx.search(w)
        if m:
            other = b if m.group(1) == "z" else a
            out.append(rx.sub(other, w, count=1))
    return out


@lru_cache(maxsize=None)
def zipf(w: str) -> float:
    """How common an English word is: 0 = unknown, 3 = common, 7 = "the"."""
    return zipf_frequency(w, "en")


def _splittable(word: str, rest: str) -> bool:
    # send "sub vocal" for "subvocal", but never "inter nal" or "pre diction"
    rest = rest.rstrip("*")
    return len(rest) >= 4 and zipf(rest) > 0 and zipf(word.rstrip("*")) < 3


MIN_ZIPF = 1.2   # rarer generated forms are mostly not words
_SUFFIXES = ("ically", "ation", "ition", "ment", "ally", "ion", "ing", "ive", "ily", "ly", "ed")


@lru_cache(maxsize=None)
def family(w: str) -> tuple[str, ...]:
    """The word and the real words made from it by common suffixes:
    adverbs (silent -> silently), and verb and noun forms (articulate ->
    articulated, articulation; verbalize -> verbalization)."""
    if w.endswith("*") or len(w) < 3 or not w.isalpha():
        return (w,)
    stems = {w}
    for suf in _SUFFIXES:
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            s = w[: -len(suf)]
            stems |= {s, s + "e", s + "ate", s + "ic"} | ({s + "y"} if suf == "ily" else set())
    if w.endswith("sal"):
        stems.add(w[:-2] + "e")                         # rehearsal -> rehearse
    out = set()
    for s in stems:
        if re.search(r"[^aeiou]y$", s):
            out |= {s, s[:-1] + "ily", s[:-1] + "ied"}  # happy -> happily
            continue
        b = s[:-1] if s.endswith("e") else s
        out |= {s, s + "ly", s + "ally", b + "ing", b + "ed", s + "d",
                b + "ion", b + "ation", s + "ment", b + "ive", b + "ization"}
        if s.endswith("le"):
            out.add(s[:-1] + "y")                       # simple -> simply
        if s.endswith(("ize", "ise")):
            out.add(s[:-1] + "ation")
    return (w,) + tuple(sorted(x for x in out - {w} if zipf(x) >= MIN_ZIPF))


def _word_rx(w: str) -> str:
    star = w.endswith("*")
    body = re.escape(w.rstrip("*"))
    body = re.sub(r"(?<=[a-z]{3})i[sz](?=e[ds]?$|ing$|ation)", "i[sz]", body)
    return body + (r"[a-z]*" if star else "")


# ---------------------------------------------------------------- terms

@dataclass(frozen=True)
class Term:
    text: str                       # cleaned canonical form
    group: str = ""
    send: bool = True               # False: used only for the local check
    slots: tuple[str, ...] = field(default=(), compare=False)
    joins: tuple[tuple[str, ...], ...] = field(default=(), compare=False)
    within: int = field(default=0, compare=False)   # >0: words may be this far apart

    @classmethod
    def make(cls, raw: str, group: str = "", send: bool = True, within: int = 0) -> "Term":
        text = clean(raw)
        slots, joins = [], []
        for i, w in enumerate(_SPLIT.split(text)):
            if not w:
                continue
            m = _PREFIX.match(w)
            parts = [m.group(1), m.group(2)] if m else [w]
            for j, p in enumerate(parts):
                if slots:
                    # inside a prefixed word: "", "-" or " "; after a bare
                    # prefix word ("self talk"): also ""; else " " or "-"
                    joins.append(((" ", "-", "") if _splittable(w, p) else _SOFT)
                                 if (m and j == 1) else
                                 (" ", "-", "") if slots[-1] in PREFIXES else (" ", "-"))
                slots.append(p)
        return cls(text, group, send, tuple(slots), tuple(joins), within)

    # -------- strings for search engines
    def literals(self, v: Variants = Variants(), tokenized: bool = True) -> list[str]:
        """Strings to send, canonical first. tokenized engines treat
        "inner-speech" as "inner speech", so hyphen forms are dropped."""
        if not self.slots:
            return []
        slot_forms = []
        for i, s in enumerate(self.slots):
            forms = spelling_forms(s) if v.spelling else [s]
            if i == len(self.slots) - 1 and v.plural:
                forms = list(dict.fromkeys(p for f in forms for p in plural_forms(f)))
            slot_forms.append(forms)
        # one separator style per variant (all spaces, or all hyphens), so a
        # four-word term gives two forms, not 2**3; "" after a bare prefix
        # word ("self talk" -> "selftalk") is varied on its own
        styles = [" ", "-"] if v.separators else [None]
        if tokenized:
            styles = [" "] if v.separators else [None]
        out = [self.text] if not tokenized or "-" not in self.text else []
        for words in itertools.product(*slot_forms):
            for style in styles:
                choices = []
                for k, j in enumerate(self.joins):
                    base = self._canon_join(k) if style is None or j == _SOFT else style
                    if tokenized and base == "-":
                        base = " "
                    alts = [base] + ([""] if v.separators and "" in j and j != _SOFT else [])
                    choices.append(alts)
                for seps in itertools.product(*choices):
                    out.append(words[0] + "".join(sep + w for sep, w in zip(seps, words[1:])))
            if len(out) > MAX_VARIANTS * 4:
                break
        if v.wildcard and not self.text.endswith("*"):
            stem = _wild_stem(self.slots[-1])
            if stem:
                base = self.text[: len(self.text) - len(self.slots[-1])]
                out.append(base + stem + "*")
        out = list(dict.fromkeys(o for o in out if o))
        return out[:MAX_VARIANTS]

    def _canon_join(self, k: int) -> str:
        # the separator the canonical text uses between slots k and k+1
        joined = "".join(self.slots[: k + 1])
        pos, n = 0, 0
        for ch in self.text:
            if n == len(joined):
                break
            if ch.isalnum() or ch in "*'/":
                n += 1
            pos += 1
        nxt = self.text[pos:pos + 1]
        return nxt if nxt in (" ", "-") else ""

    # -------- regex for local matching
    def pattern(self, families: bool = True) -> str:
        parts = []
        last = len(self.slots) - 1
        for i, s in enumerate(self.slots):
            forms = family(s) if families and s not in PREFIXES else (s,)
            if i == last and not s.endswith("*"):
                forms = [p for f in forms for p in plural_forms(f)]
            forms = sorted(set(forms), key=len, reverse=True)
            parts.append(_word_rx(forms[0]) if len(forms) == 1 else
                         "(?:" + "|".join(_word_rx(f) for f in forms) + ")")
        return SEP.join(parts)


def _wild_stem(w: str) -> str:
    if w.endswith("*") or len(w) < 5:
        return ""
    return plural_forms(w)[-1] if w.endswith("s") and len(plural_forms(w)) > 1 else w


def dedupe(terms: list[Term]) -> list[Term]:
    seen, out = set(), []
    for t in terms:
        k = key(t.text)
        if t.text and k not in seen:
            seen.add(k)
            out.append(t)
    return out


def expand(text: str) -> list[str]:
    """Brace alternatives, as in a shell: "{covert,silent} {verb,word} generation"
    gives four phrases; "{,x}" makes x optional; braces nest. Spaces left
    around an empty choice are squeezed."""
    return list(dict.fromkeys(" ".join(x.split()) for x in _expand(str(text))))


def _expand(text: str) -> list[str]:
    start = text.find("{")
    if start < 0:
        if "}" in text:
            raise ValueError(f"unbalanced braces in {text!r}")
        return [text]
    depth, parts, last = 0, [], start + 1
    for i in range(start, len(text)):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                parts.append(text[last:i])
                head, tail = text[:start], text[i + 1:]
                out = []
                for alt in parts:
                    for a in _expand(alt):
                        out += [head + a + rest for rest in _expand(tail)]
                return out
        elif c == "," and depth == 1:
            parts.append(text[last:i])
            last = i + 1
    raise ValueError(f"unbalanced braces in {text!r}")


def expand_all(items) -> list[str]:
    """expand() over a list, keeping order and dropping repeats."""
    return list(dict.fromkeys(x for item in items or [] for x in expand(item)))


# ---------------------------------------------------------------- matching

def _wrap(body: str) -> str:
    return rf"(?<![a-z0-9])(?:{body})(?![a-z0-9])"


class Matcher:
    """f(text) -> the terms found in text. One combined regex rejects texts
    with no term at all (most of them); only texts that pass are checked
    term by term, so overlapping terms are all reported."""

    def __init__(self, terms: list[Term], families: bool = True):
        self.terms = list(terms)
        pats = [t.pattern(families) for t in self.terms]
        self._rx = [re.compile(_wrap(p), re.I) for p in pats]
        self._any = re.compile(_wrap("|".join(pats)), re.I) \
            if self.terms else None

    def find(self, text: str) -> list[str]:
        if not self._any or not text:
            return []
        text = split_camel(text)
        if not self._any.search(text):
            return []
        return [t.text for t, rx in zip(self.terms, self._rx) if rx.search(text)]

    __call__ = find


class Near:
    """Places where a word from every row is within `within` words of a word
    from the first row, in any order: "covertly generated", "read the word
    silently". Phrases in `skip` ("silent reading", as written or plural) are
    ignored; other forms ("silently read") still count."""

    def __init__(self, name: str, rows: list[list[str]], within: int = 4,
                 families: bool = True, skip: list[str] = ()):
        self.name, self.within = name, int(within)
        self._rows = [re.compile(_wrap("|".join(Term.make(x).pattern(families) for x in r)), re.I)
                      for r in rows]
        self._skip = re.compile(_wrap("|".join(Term.make(x).pattern(False) for x in skip)), re.I) \
            if skip else None

    def find(self, text: str) -> list[str]:
        text = split_camel(text)
        if self._skip:
            text = self._skip.sub(" | ", text)
        words = [m.start() for m in re.finditer(r"[a-z0-9']+", text, re.I)]

        def at(pos):  # index of the word at or after pos
            lo, hi = 0, len(words)
            while lo < hi:
                mid = (lo + hi) // 2
                if words[mid] < pos:
                    lo = mid + 1
                else:
                    hi = mid
            return lo

        hits = []
        for rx in self._rows:
            ms = [(at(m.start()), at(m.end()) - 1, m.start(), m.end()) for m in rx.finditer(text)]
            if not ms:
                return []
            hits.append(ms)
        out = set()
        for a in hits[0]:
            span = [a]
            for row in hits[1:]:
                near = [b for b in row if (b[0] > a[1] and b[0] - a[1] - 1 <= self.within)
                        or (b[1] < a[0] and a[0] - b[1] - 1 <= self.within)]
                if not near:
                    break
                span.append(min(near, key=lambda b: abs(b[0] - a[0])))
            else:
                lo, hi = min(x[2] for x in span), max(x[3] for x in span)
                out.add(" ".join(text[lo:hi].lower().split())[:80])
        return sorted(p for p in out if not any(q != p and q in p for q in out))
