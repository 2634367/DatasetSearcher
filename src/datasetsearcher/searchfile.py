"""*.search.yaml: everything about one search. See searches/ for examples
and `dsearch new <name>` for a commented template.

    name: inner_speech
    description: ...
    kind: datasets                  # or [datasets, papers, code]: every enabled provider of that kind
    deep: false                     # the one switch for a thorough run (or --deep / --no-deep)
    find:                           # concepts, one row of synonyms each; a word from every row
      - [inner, covert, silent]     #   is combined: "covert speech", "silent naming", ...
      - [speech, naming]
    within: 4                       # row words may be this many words apart (default 4)
    also: [self-talk]               # stand-alone phrases
    not: [silent reading]           # combinations to leave out
    filters:                        # local, after fetching
      - {mode: none, terms: [EEG]}  # any | all | none | at_least (with n)
    providers:                      # add, drop (false) or tune providers
      github: false
    variants: {plural: true, separators: true, spelling: true, wildcard: false, families: true}
    keep: all                       # all hits, or only `matched` ones (enumerated archives: always matched)
    cap: 1000                       # most records per query (default from config.yaml)

The combinations are sent as phrases, or as proximity searches ("covert
speech"~4) where a site supports them. Screening finds the row words within
`within` words of each other in any order and form ("read the word silently").
A combination is only used to screen when its first-row part has more than
one word ("in their head") or any part has a *. Items take shell-style
braces: "{verb,word} generation" is two; "{,x}" makes x optional. Quote an
item that starts with "{". A sent term that contains a shorter sent term
("inner speech decoding" and "inner speech") is left to the shorter one;
`dsearch plan` lists these. deep: true reads files / full text where a
provider can, and the run is named <name>-deep.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

import itertools

import yaml

from .terms import Matcher, Near, Term, Variants, dedupe, expand_all

TOP = {"name", "description", "kind", "providers", "variants", "find", "within", "also",
       "not", "filters", "keep", "deep", "cap"}
PROVIDER_KEYS = {"use_terms", "queries", "deep", "cap"}
KINDS = {"datasets", "papers", "code"}


class SearchFileError(ValueError):
    pass


@dataclass
class ProviderPlan:
    name: str
    use_terms: bool = True
    queries: list[str] = field(default_factory=list)   # raw queries, sent as written
    deep: bool = False
    cap: int | None = None
    options: dict = field(default_factory=dict)        # provider-specific options


@dataclass
class Filter:
    mode: str
    matcher: Matcher
    n: int = 1

    def passes(self, text: str) -> bool:
        hits = len(self.matcher.find(text))
        return {"any": hits >= 1, "all": hits == len(self.matcher.terms),
                "none": hits == 0, "at_least": hits >= self.n}[self.mode]


@dataclass
class Search:
    path: Path | None
    raw: dict
    name: str
    description: str
    variants: Variants
    terms: list[Term]
    kinds: list[str]
    near: list[Near]
    filters: list[Filter]
    keep: str
    deep: bool
    cap: int | None
    covered: dict[str, str] = field(default_factory=dict)   # term -> shorter term that finds it

    def matcher(self) -> Matcher:
        return Matcher(self.terms, self.variants.families)

    def sent_terms(self) -> list[Term]:
        return [t for t in self.terms if t.send]

    def plans(self, registry: dict, cfg, only: list[str] | None = None) -> list[ProviderPlan]:
        """The providers this search uses, in name order. A dataset search also
        uses paper indexes that declare a data_filter, limited to papers that
        link a data repository; their linked records go to linked.csv."""
        specs = self.raw.get("providers") or {}
        unknown = set(specs) - set(registry)
        if unknown:
            raise SearchFileError(f"providers: unknown provider(s) {sorted(unknown)}; "
                                  f"known: {sorted(registry)}")
        names = {n for n, cls in registry.items() if cls.kind in self.kinds and cfg.enabled(n)}
        via_papers = "datasets" in self.kinds and "papers" not in self.kinds
        if via_papers:  # datasets found through the papers that link them
            names |= {n for n, cls in registry.items() if cls.data_filter and cfg.enabled(n)}
        names |= {n for n, s in specs.items() if s is not False}
        names -= {n for n, s in specs.items() if s is False}
        if only:
            bad = set(only) - set(registry)
            if bad:
                raise SearchFileError(f"--providers: unknown provider(s) {sorted(bad)}")
            names = set(only)
        out = []
        for n in sorted(names):
            spec = specs.get(n)
            spec = {} if spec in (None, True) else dict(spec)
            p = ProviderPlan(n)
            p.use_terms = bool(spec.pop("use_terms", True))
            p.deep = self.deep and bool(spec.pop("deep", True)) and registry[n].has_deep()
            p.cap = spec.pop("cap", self.cap)
            p.queries = _words(self.path, f"providers.{n}.queries", spec.pop("queries", None))
            if via_papers and registry[n].data_filter and registry[n].kind == "papers":
                spec.setdefault("filter", registry[n].data_filter)
            p.options = spec  # validated by the provider's constructor
            out.append(p)
        return out


def _err(path, msg):
    raise SearchFileError(f"{path or 'search'}: {msg}")


def load_search(path: str | Path, deep: bool | None = None) -> Search:
    """deep, when given, overrides the file's own deep: value."""
    p = Path(path)
    try:
        raw = yaml.safe_load(p.read_text()) or {}
    except yaml.YAMLError as e:
        hint = " (quote items that start with {)" if "{" in p.read_text() else ""
        raise SearchFileError(f"{p}: not valid YAML{hint}: {e}") from None
    return parse_search(raw, p, deep)


def _words(path, where: str, items) -> list[str]:
    """A list of strings, brace-expanded."""
    if items is None:
        return []
    if not isinstance(items, list):
        _err(path, f"{where}: a list")
    for x in items:
        if isinstance(x, (dict, list)):
            _err(path, f"{where}: {x!r} is not a string; quote items that start with {{")
    try:
        return expand_all([str(x) for x in items])
    except ValueError as e:
        _err(path, f"{where}: {e}")


def _covered(terms: list[Term]) -> dict[str, str]:
    """Sent terms whose words contain a shorter sent term's words."""
    def ws(t):
        return tuple(t.text.lower().replace("-", " ").split())
    short = [(ws(t), t.text) for t in terms if t.send and "*" not in t.text]
    out = {}
    for t in terms:
        if not t.send:
            continue
        w = ws(t)
        for s, text in short:
            n = len(s)
            if n < len(w) and any(w[i:i + n] == s for i in range(len(w) - n + 1)):
                out[t.text] = text
                break
    return out


def parse_search(raw: dict, path: Path | None = None, deep: bool | None = None) -> Search:
    if not isinstance(raw, dict):
        _err(path, "must be a mapping")
    if deep is not None:
        raw = {**raw, "deep": bool(deep)}
    deep = bool(raw.get("deep", False))
    unknown = set(raw) - TOP
    if unknown:
        _err(path, f"unknown setting(s) {sorted(unknown)}; known: {sorted(TOP)}")
    name = str(raw.get("name") or (path.name.split(".")[0] if path else "")).strip()
    if not name or not name.replace("_", "").replace("-", "").isalnum():
        _err(path, "name: letters, digits, - and _ only")
    if deep:
        name += "-deep"
    kinds = raw.get("kind", [])
    kinds = [kinds] if isinstance(kinds, str) else list(kinds or [])
    if set(kinds) - KINDS:
        _err(path, f"kind: one or more of {sorted(KINDS)}")
    for n, s in (raw.get("providers") or {}).items():
        if not (s is None or isinstance(s, (bool, dict))):
            _err(path, f"providers.{n}: true, false or a mapping")
    try:
        variants = Variants.from_dict(raw.get("variants"))
    except ValueError as e:
        _err(path, str(e))
    within = raw.get("within", 4)
    if not isinstance(within, int) or isinstance(within, bool) or within < 0:
        _err(path, "within: a whole number of words")
    rows = raw.get("find") or []
    if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
        _err(path, "find: a list of rows, each a list of words: [[inner, covert], [speech]]")
    rows = [_words(path, f"find[{i}]", r) for i, r in enumerate(rows)]
    if any(not r for r in rows):
        _err(path, "find: a row is empty")
    nots = _words(path, "not", raw.get("not"))
    drop = Matcher([Term.make(x) for x in nots], families=False)

    terms = []
    if len(rows) == 1:
        terms += [Term.make(x, "find") for x in rows[0]]
    elif rows:
        for combo in itertools.product(*rows):
            text = " ".join(combo)
            if drop.find(text):
                continue
            if " " not in combo[0] and "*" not in text:  # the rest is left to the near check
                terms.append(Term.make(text, "find", True, within))
    terms += [Term.make(x, "also") for x in _words(path, "also", raw.get("also"))]
    terms = dedupe(terms)
    covered = _covered(terms)
    terms = [replace(t, send=False) if t.text in covered else t for t in terms]
    if not terms and not any(isinstance(s, dict) and s.get("queries")
                             for s in (raw.get("providers") or {}).values()):
        _err(path, "no find, no also and no provider queries: nothing to search for")
    near = [Near("find", rows, within, variants.families, nots)] if len(rows) > 1 else []

    filters = []
    for i, f in enumerate(raw.get("filters") or []):
        mode = f.get("mode")
        if mode not in ("any", "all", "none", "at_least") or not f.get("terms"):
            _err(path, f"filters[{i}]: mode any|all|none|at_least and terms: [...]")
        words = _words(path, f"filters[{i}].terms", f["terms"])
        filters.append(Filter(mode, Matcher([Term.make(t) for t in words], variants.families), int(f.get("n", 1))))

    keep = raw.get("keep", "all")
    if keep not in ("all", "matched"):
        _err(path, "keep: all or matched")
    return Search(path, raw, name, str(raw.get("description", "")), variants, terms,
                  kinds, near, filters, keep, deep, raw.get("cap"), covered)
