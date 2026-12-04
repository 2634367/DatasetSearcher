"""What every provider returns, and the data-record IDs any text can link to."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Record:
    provider: str
    id: str
    title: str = ""
    url: str = ""
    text: str = ""            # everything the local check reads: description, keywords, README...
    kind: str = "dataset"     # dataset | paper | code | model
    extra: dict = field(default_factory=dict)   # provider-specific fields kept in hits.jsonl


@dataclass
class Page:
    records: list[Record]
    next: str | None = None   # token for the next page; None = last page
    total: int | None = None  # hits the provider reports for the query


def strip_html(s: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


# Data records named in free text (papers, READMEs): (site, id pattern).
# One table for every paper provider, so "paper first" works for all of them.
ACCESSIONS = [
    ("openneuro", r"\b(ds\d{6})\b"),
    ("osf", r"osf\.io/([a-z0-9]{5})\b"),
    ("zenodo", r"(?:zenodo\.org/(?:records?|deposit)/|10\.5281/zenodo\.)(\d{5,})"),
    ("figshare", r"(?:10\.6084/m9\.figshare\.|figshare\.com/articles/(?:[^/\s]+/)*)(\d{6,})"),
    ("dryad", r"10\.5061/(dryad\.[a-z0-9]+)"),
    ("dataverse", r"10\.7910/(DVN/[A-Z0-9]{6})"),
    ("huggingface", r"huggingface\.co/datasets/([\w.-]+/[\w.-]+)"),
    ("kaggle", r"kaggle\.com/datasets/([\w.-]+/[\w.-]+)"),
    ("neurovault", r"neurovault\.org/collections/(\w+)"),
    ("dandi", r"(?:dandiarchive\.org/dandiset/|DANDI:)(\d{6})"),
    ("nemar", r"nemar\.org/dataexplorer/detail\?dataset_id=(nm\d{6})"),
    ("nitrc", r"nitrc\.org/projects/([\w-]+)"),
    ("mendeley", r"(?:data\.mendeley\.com/datasets/|10\.17632/)([a-z0-9]{10})"),
    ("github", r"github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?(?=[/\s)\].,;]|$)"),
]
_ACC = [(site, re.compile(p, re.I)) for site, p in ACCESSIONS]
# Words a paper uses when it links data on one of those sites.
REPOSITORY_WORDS = ["openneuro", "osf.io", "zenodo", "figshare", "datadryad", "dataverse",
                    "huggingface", "kaggle", "neurovault", "dandiarchive", "nemar", "nitrc",
                    "data.mendeley"]
_OSF_NOT_IDS = {"login", "about", "users", "files", "share", "prereg", "help"}


def extract_accessions(text: str) -> set[tuple[str, str]]:
    found = set()
    for site, rx in _ACC:
        for m in rx.finditer(text or ""):
            rid = m.group(1)
            if site == "osf" and rid.lower() in _OSF_NOT_IDS:
                continue
            if site in ("openneuro", "osf", "nemar"):
                rid = rid.lower()
            found.add((site, rid.rstrip(".")))
    return found
