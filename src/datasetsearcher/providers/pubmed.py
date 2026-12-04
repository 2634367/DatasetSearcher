"""PubMed via NCBI E-utilities: esearch for a page of ids (offset paging),
then efetch XML for those ids to get abstracts. Its syntax is quoted phrases,
OR, and a trailing * on single words, i.e. LUCENE (no * inside phrases)."""
import re
import xml.etree.ElementTree as ET

from ..records import Page, Record
from ..syntax import LUCENE
from .base import Provider, next_offset

API = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _text(el) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip() if el is not None else ""


class PubMed(Provider):
    name = "pubmed"
    kind = "papers"
    syntax = LUCENE
    keys = ("ncbi",)
    home = "https://pubmed.ncbi.nlm.nih.gov"
    min_interval = 0.34                 # 3 requests/s without a key
    options = {"filter": ""}            # appended with AND, e.g. "hasabstract"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        if self.key and self.min_interval == type(self).min_interval:
            self.min_interval = 0.1     # 10 requests/s with a key

    def _common(self) -> dict:
        p = {"tool": "datasetsearcher"}
        if self.key:
            p["api_key"] = self.key
        if self.contact:
            p["email"] = self.contact
        return p

    def search(self, query, token, cap):
        size = min(500, max(25, cap))
        start = int(token or 0)
        term = f"({query}) AND ({self.opts['filter']})" if self.opts["filter"] else query
        s = self.get(f"{API}/esearch.fcgi", params={
            **self._common(), "db": "pubmed", "term": term, "retmode": "json",
            "retstart": start, "retmax": size})["esearchresult"]
        ids = s.get("idlist", [])
        total = int(s.get("count", 0))
        recs = []
        if ids:
            xml = self.get(f"{API}/efetch.fcgi", as_json=False, params={
                **self._common(), "db": "pubmed", "id": ",".join(ids),
                "retmode": "xml", "rettype": "abstract"})
            recs = self.parse(xml)
        return Page(recs, next_offset(token, len(ids), size, total), total)

    def parse(self, xml: str) -> list[Record]:
        recs = []
        # one article at a time, so a malformed or cut-off article costs only itself
        for chunk in re.findall(r"<PubmedArticle>.*?</PubmedArticle>", xml, re.S):
            try:
                a = ET.fromstring(chunk)
            except ET.ParseError:
                continue
            pmid = _text(a.find(".//MedlineCitation/PMID"))
            ids = {i.get("IdType"): _text(i) for i in a.findall(".//PubmedData/ArticleIdList/ArticleId")}
            abstract = " ".join(_text(t) for t in a.findall(".//Abstract/AbstractText"))
            kw = " ".join(_text(k) for k in a.findall(".//KeywordList/Keyword"))
            mesh = " ".join(_text(m) for m in a.findall(".//MeshHeading/DescriptorName"))
            year = _text(a.find(".//JournalIssue/PubDate/Year")) or \
                _text(a.find(".//JournalIssue/PubDate/MedlineDate"))[:4]
            recs.append(Record(
                self.name, pmid, _text(a.find(".//ArticleTitle")),
                f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", f"{abstract} {kw} {mesh}".strip(),
                kind="paper",
                extra={"pmid": pmid, "pmcid": ids.get("pmc", ""), "doi": ids.get("doi", ""),
                       "year": year, "open_access": bool(ids.get("pmc"))}))
        return recs
