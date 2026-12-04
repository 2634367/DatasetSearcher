# DatasetSearcher

One command-line tool that searches dataset repositories, paper indexes and code hubs from a YAML search file, with progress bars, clean stop and resume, and PRISMA-style logs.

```bash
uv venv -p 3.13 .venv && uv pip install -e '.[dev]'
cp config.example.yaml config.yaml        # then fill in keys, or import them (below)
.venv/bin/dsearch plan searches/inner_speech.search.yaml
.venv/bin/dsearch run  searches/inner_speech.search.yaml
```

## Two kinds of file

- **`config.yaml`** (gitignored): this machine. Keys, contact email, output and cache folders, caps, provider on/off and options. Keys can be values or `env:NAME`, `file:PATH`, `cmd:COMMAND` (GitHub uses `cmd:gh auth token`). `dsearch keys import <other config.yaml>` copies matching keys from another tool's config (PaperReferenceManager, DatasetDownloader).
- **`searches/*.search.yaml`**: one search. `find:` lists concepts as rows of synonyms; the engine combines a word from each row into phrases, sends them (as proximity searches where a site supports them) and screens hits for the row words near each other. `also:` adds stand-alone phrases, `not:` drops combinations, and one `deep:` switch makes a run thorough. Items take braces: `'{verb,word} generation'` is two. A phrase that contains a shorter sent one is not sent again. `dsearch new <name>` writes a commented template. Check each change with `dsearch plan`.

## Commands

| command | what it does |
|---|---|
| `dsearch plan FILE [--deep]` | the exact queries each provider would send |
| `dsearch run FILE [-p zenodo,osf] [--deep]` | run it; one progress bar per provider. `--deep` overrides the file's `deep:` |
| `dsearch run FILE -o PROVIDER.OPTION=VALUE` | set a provider option for this run only, e.g. `-o openneuro.batch_papers=20`; the run summary lists requests sent per hub |
| `dsearch stop [RUN]` / Ctrl-C | finish requests in flight, save, stop |
| `dsearch resume [RUN] [-o PROVIDER.OPTION=VALUE]` | carry on from the page it was on, optionally with changed provider options |
| `dsearch cancel [RUN]` | end a run for good, keeping what it got |
| `dsearch status [NAME]` | every run, per provider: done / total, failures, last error |
| `dsearch providers [-v]` | hubs, kind, query syntax, deep pass, key status, options |
| `dsearch check` | one small query per hub: reachable? key accepted? |
| `dsearch keys list` / `keys import PATH` | key status (never values) / import |

A run lives in `results/<search>/<run id>/` (`results/<search>-deep/` for deep runs): `state.sqlite` (every query and page, so stops lose nothing), a copy of the search file, and the outputs, rewritten whenever the run stops or ends:

- `log.csv`: every query sent, exactly as sent, with reported and retrieved counts and status.
- `hits.csv` / `hits.jsonl`: one row per record. `matched` lists the terms found in the record's own text, `deep_matched` those found only in files or full text read by the deep pass, `near` the proximity phrases, and `queries` the queries that returned the record.
- `linked.csv`: data records (OpenNeuro, OSF, Zenodo, figshare, Dryad, Dataverse, Hugging Face, Kaggle, DANDI, ...) named in papers that matched.
- `run.yaml`: status, dates, per-provider counts, and the search as run.

## How it is built

- `terms.py` builds every term's variants once: separators (`self-talk`, `self talk`, `selftalk`), plurals (`speech`/`speeches`, `phonemes`/`phoneme`), US/UK spelling (`-ize`/`-ise`), wildcards (`imagin*`), and prefixed words split (`subvocal` / `sub vocal`) when the rest is a real word. The same module compiles the local matcher that re-checks every hit (case, camelCase, separators and plurals tolerated) and also accepts each word's family (`silent` / `silently`, `articulate` / `articulation`), keeping only real English words (wordfreq).
- `syntax.py`: each provider only declares how its search box reads queries (`LUCENE`, `PHRASE`, `SUBSTRING`, `LOCAL`, or a tweak of one). One renderer turns the terms into that provider's queries: where OR works, many phrases are ORed into one long query (and a query with more hits than the cap is split in half at run time, so nothing is cut off); elsewhere one query per variant. Proximity (`"covert speech"~4`) and wildcards are used only where a site allows them.
- `http.py`: one client for all hubs, with retries, `Retry-After`, per-hub rate limits, a response cache and an immediate stop. Keys are redacted from errors and never cached.
- `providers/<name>.py`: one file per hub, usually 30–60 lines. A hub either answers queries (`mode = "query"`) or is listed in full and screened locally (`mode = "enumerate"`: OpenNeuro, NeuroVault, DANDI, NEMAR, NITRC, EBRAINS). An optional `deep()` reads more per record (OpenNeuro sidecars, events and citing papers; Europe PMC full text); it runs only when the search is deep. OpenNeuro's `batch_papers` option looks up citing papers for many datasets in one Europe PMC search and reads each returned paper to see which datasets it mentions (off by default; whether it saves requests depends on how often the datasets are cited).
- `runner.py` / `runstate.py`: tasks, paging, caps, progress, stop, resume, cancel.

### Adding a hub

Drop `providers/<name>.py` with a `Provider` subclass (copy `zenodo.py` for page numbers, `osf.py` for next links, `openneuro.py` for list-everything), record a fixture with `.venv/bin/python tests/fixturetools.py <name> '<query>'`, and run `pytest`. Other packages can register hubs under the `datasetsearcher.providers` entry point.

## Keys

`dsearch providers` shows which are set. GitHub and Kaggle require one; the rest only raise limits.

- Contact email: set `DSEARCH_CONTACT_EMAIL` in your shell profile. It goes to Europe PMC, OpenAlex, Crossref and NCBI as `mailto`.
- Kaggle: put `kaggle.json` in `~/.kaggle/`.
- Semantic Scholar and NCBI keys are optional.
