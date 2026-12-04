"""The variant engine: the only place spelling rules live, so the only regex tests."""
import pytest

from datasetsearcher.terms import Matcher, Near, Term, Variants, clean, dedupe, expand, family, plural_forms


@pytest.mark.parametrize("word,forms", [
    ("speech", ["speech", "speeches"]), ("phonemes", ["phonemes", "phoneme"]),
    ("story", ["story", "stories"]), ("stories", ["stories", "story"]),
    ("analysis", ["analysis"]), ("task", ["task", "tasks"]), ("imagin*", ["imagin*"]),
])
def test_plural_forms(word, forms):
    assert plural_forms(word) == forms


def test_clean_and_dedupe():
    assert clean(' "Inner  Speech (IS)" ') == "inner speech"
    ts = dedupe([Term.make(x) for x in ["self-talk", "self talk", "selftalk", "inner speech"]])
    assert [t.text for t in ts] == ["self-talk", "inner speech"]


def test_literals_tokenized_vs_substring():
    t = Term.make("self-talk")
    assert t.literals(Variants(), tokenized=True) == ["self talk", "selftalk", "self talks", "selftalks"]
    sub = t.literals(Variants(plural=False), tokenized=False)
    assert sub[:3] == ["self-talk", "self talk", "selftalk"]


def test_no_junk_prefix_splits():
    assert Term.make("subject").literals(Variants(plural=False)) == ["subject"]
    assert Term.make("internal speech").literals(Variants(plural=False)) == ["internal speech"]


def test_spelling_and_wildcard():
    lits = Term.make("subvocalization").literals(Variants(plural=False, wildcard=True))
    assert "subvocalisation" in lits and "subvocalization*" in lits


def test_variants_off_is_exact():
    off = Variants(plural=False, separators=False, spelling=False)
    assert Term.make("covert verb generation").literals(off) == ["covert verb generation"]


@pytest.mark.parametrize("text,found", [
    ("The selfTalk task", ["self-talk"]),
    ("task-innerSpeech_bold", ["inner speech"]),
    ("sub-vocalisations were recorded", ["subvocalization"]),
    ("an imagined phoneme", ["imagined phonemes"]),
    ("covert_verb_generation", ["covert verb generation"]),
    ("inner speeches and dinner speech", ["inner speech"]),
    ("dinner speech", []),
    ("imagined stories", ["imagin*"]),
])
def test_matcher(text, found):
    m = Matcher([Term.make(x) for x in ["self-talk", "inner speech", "subvocalization",
                                        "imagined phonemes", "covert verb generation", "imagin*"]])
    got = m.find(text)
    assert set(found) <= set(got) and (found or not got)


def test_matcher_reports_overlapping_terms():
    m = Matcher([Term.make("inner speech"), Term.make("inner speech decoding")])
    assert m.find("inner speech decoding with fMRI") == ["inner speech", "inner speech decoding"]


def test_near():
    n = Near("covert", [["silently", "covertly", "in their head"], ["read*", "generat*", "say*"]], 4)
    assert n.find("They read the word silently. Participants covertly generated a verb. "
                  "Say it in their head. Silently, nothing else here at all to see read.") == [
        "covertly generated", "read the word silently", "say it in their head"]


@pytest.mark.parametrize("text,out", [
    ("inner speech", ["inner speech"]),
    ("{covert,silent} {verb,word} generation",
     ["covert verb generation", "covert word generation", "silent verb generation", "silent word generation"]),
    ("{covert,} fluency", ["covert fluency", "fluency"]),
    ("say{,s,ing}", ["say", "says", "saying"]),
    ("without {speaking,moving {their,the} lips}",
     ["without speaking", "without moving their lips", "without moving the lips"]),
])
def test_expand(text, out):
    assert expand(text) == out


@pytest.mark.parametrize("bad", ["a {b", "a }b", "{a,{b}"])
def test_expand_unbalanced(bad):
    with pytest.raises(ValueError):
        expand(bad)


def test_word_families_are_real_words():
    assert family("silent") == ("silent", "silently")
    assert {"articulated", "articulation"} <= set(family("articulate"))
    assert "rehearse" in family("rehearsal")
    assert family("speech") == ("speech",) and "vocation" not in family("vocal")


def test_families_widen_the_local_check_only():
    t = Term.make("covert articulation")
    m = Matcher([t])
    assert m.find("they covertly articulated each word") == ["covert articulation"]
    assert not Matcher([t], families=False).find("covertly articulated")
    assert t.literals() == ["covert articulation", "covert articulations"]


def test_prefix_split_sent_only_for_rare_words():
    assert "sub vocal speech" in Term.make("subvocal speech").literals()
    assert Term.make("internal speech").literals() == ["internal speech", "internal speeches"]
    assert not any(" " in x for x in Term.make("prediction").literals())


def test_near_skips_and_takes_more_rows():
    n = Near("c", [["silent"], ["reading"]], 4, skip=["silent reading"])
    assert n.find("silent reading") == [] and n.find("they were reading silently") == ["reading silently"]
    three = Near("c", [["covert"], ["speech"], ["fmri"]], 3)
    assert three.find("covert speech during fMRI") == ["covert speech during fmri"]
    assert three.find("covert speech") == []
    assert Matcher([Term.make("fMRI")]).find("during fMRI scans") == ["fmri"]
