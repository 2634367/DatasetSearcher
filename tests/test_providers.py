"""Every provider parses its recorded response the same way it did when the
fixture was recorded (tests/fixturetools.py), and every registered provider
has a fixture."""
import json
from pathlib import Path

import pytest

from datasetsearcher.providers import load_errors, registry
from fixturetools import ReplayHttp, fake_keys, summary

FIX = Path(__file__).parent / "fixtures"


def test_all_providers_load():
    assert load_errors() == {}


@pytest.mark.parametrize("name", sorted(registry()))
def test_provider_fixture(name):
    path = FIX / f"{name}.json"
    assert path.exists(), f"record one: .venv/bin/python tests/fixturetools.py {name} '<query>'"
    fx = json.loads(path.read_text())
    cls = registry()[name]
    page = cls(ReplayHttp(fx["responses"]), fake_keys(cls)).search(fx["query"], None, 5)
    assert json.loads(json.dumps(summary(page), default=str)) == fx["expect"]
    for r in page.records:
        assert r.provider == name and r.id, "every record needs its provider and an id"
