"""The search file: concept rows, the deep switch and braces."""
import pytest

from datasetsearcher.config import Config
from datasetsearcher.providers.base import Provider
from datasetsearcher.searchfile import SearchFileError, load_search, parse_search
from datasetsearcher.syntax import LUCENE


class Hub(Provider):
    name = "hub"
    kind = "datasets"
    syntax = LUCENE


class Papers(Provider):
    name = "papers"
    kind = "papers"
    syntax = LUCENE


class Reader(Hub):
    name = "reader"

    def deep(self, record):
        return ""


REG = {"hub": Hub, "papers": Papers, "reader": Reader}
RAW = {"name": "t", "kind": "datasets",
       "find": [["inner", "covert"], ["speech"]],
       "providers": {"papers": {"use_terms": False, "queries": ["covertly"]}}}


def cfg(tmp_path):
    return Config(tmp_path / "config.yaml", {"output_dir": str(tmp_path / "out")})


def plans(s, tmp_path):
    return {p.name: p for p in s.plans(REG, cfg(tmp_path))}


def test_quick_run_does_not_read(tmp_path):
    s = parse_search(RAW)
    ps = plans(s, tmp_path)
    assert s.name == "t" and set(ps) == {"hub", "reader", "papers"}
    assert not any(p.deep for p in ps.values())


def test_deep_switch_only_turns_on_reading(tmp_path):
    s = parse_search({**RAW, "deep": True})
    ps = plans(s, tmp_path)
    assert s.name == "t-deep" and set(ps) == {"hub", "reader", "papers"}
    assert ps["reader"].deep and not ps["hub"].deep          # hub has no deep()
    assert ps["papers"].queries == ["covertly"]


def test_override_beats_file_and_provider_can_opt_out(tmp_path):
    raw = {**RAW, "deep": True, "providers": {**RAW["providers"], "reader": {"deep": False}}}
    assert parse_search(raw, deep=False).name == "t"
    assert not plans(parse_search(raw), tmp_path)["reader"].deep


def test_rows_are_combined_sent_and_screened():
    s = parse_search({**RAW, "find": [["covert", "in their head"], ["{verb,word} generation", "say*"]],
                      "also": ["self-talk", "covert verb generation task"], "not": ["covert word generation"]})
    assert [t.text for t in s.sent_terms()] == ["covert verb generation", "self-talk"]
    assert s.covered == {"covert verb generation task": "covert verb generation"}
    assert s.sent_terms()[0].within == 4
    assert s.near[0].find("they say it in their head") == ["say it in their head"]
    assert s.near[0].find("words were generated covertly") == []      # word generation, not generat*
    assert s.near[0].find("a verb generation task done covertly") == ["verb generation task done covertly"]


def test_one_row_is_a_plain_list_and_within_is_checked():
    s = parse_search({**RAW, "find": [["inner speech", "self-talk"]]})
    assert [t.text for t in s.terms] == ["inner speech", "self-talk"] and not s.near
    with pytest.raises(SearchFileError, match="within"):
        parse_search({**RAW, "within": "near"})
    with pytest.raises(SearchFileError, match="rows"):
        parse_search({**RAW, "find": ["inner", "speech"]})


def test_unquoted_brace_is_explained(tmp_path):
    with pytest.raises(SearchFileError, match="quote"):
        parse_search({**RAW, "also": [{"inner": None, "covert": None}]})
    f = tmp_path / "x.search.yaml"
    f.write_text("name: x\nalso:\n- {inner,covert} speech\n")
    with pytest.raises(SearchFileError, match="quote"):
        load_search(f)


def test_combos_is_gone():
    with pytest.raises(SearchFileError, match="combos"):
        parse_search({**RAW, "combos": {"enabled": False}})


def test_braces_in_queries(tmp_path):
    raw = {**RAW, "providers": {"papers": {"use_terms": False, "queries": ["{covertly,silently} AND fMRI"]}}}
    assert plans(parse_search(raw), tmp_path)["papers"].queries == ["covertly AND fMRI", "silently AND fMRI"]


class Linker(Papers):
    name = "linker"
    options = {"filter": ""}
    data_filter = "(zenodo OR osf)"


def test_dataset_search_uses_papers_that_link_data(tmp_path):
    reg = {**REG, "linker": Linker}
    raw = {k: v for k, v in RAW.items() if k != "providers"}
    ps = {p.name: p for p in parse_search(raw).plans(reg, cfg(tmp_path))}
    assert set(ps) == {"hub", "reader", "linker"}             # plain paper index stays out
    assert ps["linker"].options["filter"] == "(zenodo OR osf)" and ps["linker"].use_terms
    both = {p.name: p for p in parse_search({**raw, "kind": ["datasets", "papers"]}).plans(reg, cfg(tmp_path))}
    assert "filter" not in both["linker"].options             # asked for papers: no limit
    off = parse_search({**raw, "providers": {"linker": False}}).plans(reg, cfg(tmp_path))
    assert "linker" not in {p.name for p in off}


def test_term_containing_a_shorter_one_is_not_sent():
    s = parse_search({**RAW, "find": [], "also": ["inner speech", "inner speech decoding", "inner-speech task"]})
    assert [t.text for t in s.sent_terms()] == ["inner speech"]
    assert s.covered == {"inner speech decoding": "inner speech", "inner-speech task": "inner speech"}
    assert s.matcher().find("an inner speech decoding study")
