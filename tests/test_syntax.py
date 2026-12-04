"""Each syntax kind renders the same term set as expected."""
from datasetsearcher.syntax import LOCAL, LUCENE, PHRASE, SUBSTRING, pack, render
from datasetsearcher.terms import Term, Variants

T = Term.make


def test_lucene_or_batches_quoted_variants():
    assert render(T("inner speech"), LUCENE) == ['"inner speech" OR "inner speeches"']


def test_lucene_wildcard_only_on_single_words():
    v = Variants(plural=False, spelling=False, wildcard=True)
    assert render(T("rehearsal"), LUCENE, v) == ['"rehearsal" OR rehearsal*']
    assert render(T("imagin*"), LUCENE, v) == ["imagin*"]
    assert render(T("imagined speech*"), LUCENE, v) == ['"imagined speech"']


def test_lucene_splits_long_or_lists():
    qs = render(T("subvocalization"), LUCENE.with_(max_or=3))
    assert len(qs) >= 2 and all(q.count(" OR ") <= 2 for q in qs)


def test_phrase_one_query_per_variant():
    assert render(T("inner speech"), PHRASE) == ['"inner speech"', '"inner speeches"']


def test_substring_keeps_shortest_and_hyphen_forms():
    assert render(T("inner speech"), SUBSTRING) == ["inner speech", "inner-speech"]
    assert render(T("imagin*"), SUBSTRING) == ["imagin"]


def test_local_and_unsent_terms_send_nothing():
    assert render(T("inner speech"), LOCAL) == []
    assert render(Term.make("inner speech", send=False), LUCENE) == []


def test_combined_rows_use_proximity_where_supported():
    t = Term.make("covert speech", within=4)
    assert render(t, LUCENE.with_(near="~{n}")) == ['"covert speech"~4 OR "covert speeches"~4']
    assert render(t, LUCENE) == ['"covert speech" OR "covert speeches"']
    assert render(Term.make("speech", within=4), LUCENE.with_(near="~{n}")) == ['"speech" OR "speeches"']


def test_pack_ors_whole_terms_together():
    ts = [Term.make(x) for x in ["inner speech", "covert speech", "self-talk"]]
    assert pack(ts, LUCENE) == [(ts, " OR ".join(q for t in ts for q in render(t, LUCENE)))]
    small = pack(ts, LUCENE.with_(max_or=4))
    assert [[t.text for t in x] for x, _ in small] == [["inner speech", "covert speech"], ["self-talk"]]
    assert len(pack(ts, PHRASE)) == len([q for t in ts for q in render(t, PHRASE)])
