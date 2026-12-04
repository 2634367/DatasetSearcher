"""dsearch: search every hub from a *.search.yaml file.

    dsearch plan   searches/x.search.yaml      exact queries each provider would send
    dsearch run    searches/x.search.yaml      run it (progress bars; Ctrl-C stops cleanly)
    dsearch resume [RUN]                       carry on a stopped run (default: latest)
    dsearch stop   [RUN] / dsearch cancel [RUN]
    dsearch status                             every run, per provider
    dsearch providers [-v]                     hubs, syntax, keys
    dsearch check                              can every hub be reached? keys valid?
    dsearch keys import PATH                   take keys from a PaperReferenceManager config
    dsearch new NAME                           commented search template

RUN is a run folder, a run id (2026-12-03_141500) or a search name (its latest run).
"""
from __future__ import annotations

import re
import sys
from importlib import resources
from pathlib import Path

import click
import yaml

from . import output
from .config import Config, load_config
from .providers import load_errors, registry
from .runner import Runner
from .runstate import RunState
from .searchfile import SearchFileError, load_search
from .syntax import pack


def _cfg(ctx) -> Config:
    return ctx.obj["cfg"]


def _runs(cfg: Config) -> list[Path]:
    base = cfg.output_dir
    return sorted((p.parent for p in base.glob("*/*/state.sqlite")), key=lambda p: p.name)


def _find_run(cfg: Config, ref: str | None, unfinished: bool = False) -> Path:
    runs = _runs(cfg)
    if ref:
        p = Path(ref).expanduser()
        if (p / "state.sqlite").exists():
            return p
        hits = [r for r in runs if r.name == ref] or [r for r in runs if r.parent.name == ref]
    else:
        hits = runs
    if unfinished:
        hits = [r for r in hits if RunState(r).status in ("new", "running", "stopped")]
    if not hits:
        raise click.ClickException(f"no {'unfinished ' if unfinished else ''}run found"
                                   + (f" for {ref!r}" if ref else f" under {cfg.output_dir}"))
    return hits[-1]


@click.group(help=__doc__.split("\n\n")[0])
@click.option("--config", "config_path", type=click.Path(), default=None,
              help="config.yaml (default: ./config.yaml, then ~/.config/datasetsearcher/config.yaml)")
@click.pass_context
def main(ctx, config_path):
    try:
        ctx.obj = {"cfg": load_config(config_path)}
    except (OSError, ValueError) as e:
        raise click.ClickException(str(e))


def _load(path, deep=None):
    try:
        return load_search(path, deep)
    except (OSError, SearchFileError, ValueError) as e:
        raise click.ClickException(str(e))


def _plans(cfg, search, providers, options=()):
    only = [p for x in providers for p in x.split(",") if p] or None
    try:
        plans = search.plans(registry(), cfg, only)
    except SearchFileError as e:
        raise click.ClickException(str(e))
    _set_options({p.name: p.options for p in plans}, options)
    return plans


def _set_options(by_name: dict[str, dict], options) -> None:
    """Apply -o PROVIDER.OPTION=VALUE settings to each provider's options dict."""
    reg = registry()
    for o in options:
        m = re.fullmatch(r"([\w-]+)\.(\w+)=(.*)", o)
        if not m:
            raise click.ClickException(f"--option {o!r}: expected PROVIDER.OPTION=VALUE")
        name, key, value = m.groups()
        if name not in by_name:
            raise click.ClickException(f"--option {o!r}: {name} is not in this run")
        if key not in reg[name].options and key != "min_interval":
            raise click.ClickException(f"--option {o!r}: {name} has no option {key!r}; "
                                       f"known: {sorted(reg[name].options)}")
        by_name[name][key] = yaml.safe_load(value)


def _resume_options(folder: Path, options) -> None:
    """Store -o settings in a stopped run, so it uses them from here on."""
    if not options:
        return
    st = RunState(folder)
    try:
        if st.running_pid():
            raise click.ClickException(f"{folder.name} is running; stop it first (dsearch stop)")
        plans = st.get("plans", [])
        _set_options({p["name"]: p.setdefault("options", {}) for p in plans}, options)
        st.set("plans", plans)
    finally:
        st.close()


# ---------------------------------------------------------------- plan / run

@main.command()
@click.argument("search_file", type=click.Path(exists=True))
@click.option("--providers", "-p", multiple=True, help="only these (comma-separated or repeated)")
@click.option("--deep/--no-deep", default=None, help="override the file's deep: value")
@click.option("--full", is_flag=True, help="print every query, not the first few")
@click.pass_context
def plan(ctx, search_file, providers, deep, full):
    """Show the exact queries each provider would send."""
    cfg, s = _cfg(ctx), _load(search_file, deep)
    reg = registry()
    total = 0
    click.echo(f"{s.name}: {len(s.sent_terms())} terms sent, {len(s.terms)} matched locally"
               f"{f', and row words within {s.near[0].within} of each other' if s.near else ''}")
    if s.covered:
        click.echo(f"{len(s.covered)} term(s) not sent: a shorter term already finds them")
        for t, by in s.covered.items():
            click.echo(f"  {t}  <-  {by}")
    for p in _plans(cfg, s, providers):
        cls = reg[p.name]
        if cls.mode == "enumerate":
            qs = ["(lists every record; screened locally)"]
        else:
            qs = [q for _, q in pack(s.sent_terms() if p.use_terms else [], cls.syntax, s.variants)]
            qs += p.queries
        total += 0 if cls.mode == "enumerate" else len(qs)
        flags = " +deep" if p.deep else ""
        click.secho(f"\n{p.name} [{cls.kind}, {cls.syntax.kind}{flags}]: {len(qs)} quer{'y' if len(qs) == 1 else 'ies'}",
                    bold=True)
        if p.options.get("filter"):
            click.echo(f"  each AND {p.options['filter']}")
        for q in qs if full else qs[:5]:
            click.echo(f"  {q}")
        if not full and len(qs) > 5:
            click.echo(f"  ... {len(qs) - 5} more (--full)")
    click.echo(f"\n{total} queries in all (each may take several pages)")


@main.command()
@click.argument("search_file", type=click.Path(exists=True))
@click.option("--providers", "-p", multiple=True, help="only these (comma-separated or repeated)")
@click.option("--deep/--no-deep", default=None,
              help="override the file's deep: value (read files / full text where a provider can)")
@click.option("--new", "force_new", is_flag=True, help="start a new run even if one is unfinished")
@click.option("--resume", "force_resume", is_flag=True, help="resume the unfinished run without asking")
@click.option("--option", "-o", "options", multiple=True, metavar="PROVIDER.OPTION=VALUE",
              help="set a provider option for this run, e.g. -o openneuro.batch_papers=20 "
                   "(`dsearch providers -v` lists options)")
@click.option("--quiet", "-q", is_flag=True, help="no progress bars")
@click.pass_context
def run(ctx, search_file, providers, deep, force_new, force_resume, options, quiet):
    """Run a search. Ctrl-C stops cleanly; `dsearch resume` carries on."""
    cfg, s = _cfg(ctx), _load(search_file, deep)
    if not force_new:
        try:
            prev = _find_run(cfg, s.name, unfinished=True)
        except click.ClickException:
            prev = None
        if prev and (force_resume or click.confirm(
                f"An unfinished run exists ({prev.name}). Resume it?", default=True)):
            _resume_options(prev, options)
            return _go(Runner(cfg, prev, quiet=quiet))
    plans = _plans(cfg, s, providers, options)
    if not plans:
        raise click.ClickException("no providers selected (check kind:, providers: and config.yaml)")
    _go(Runner.create(cfg, s, plans, quiet=quiet))


def _go(runner: Runner):
    click.echo(f"run folder: {runner.folder}")
    try:
        status = runner.run()
    except RuntimeError as e:
        raise click.ClickException(str(e))
    except KeyboardInterrupt:
        click.echo("\nquit. Resume with: dsearch resume " + runner.folder.name)
        sys.exit(130)
    meta = yaml.safe_load((runner.folder / "run.yaml").read_text())
    click.echo("\n" + output.table(meta))
    for p, why in (meta.get("paused") or {}).items():
        click.secho(f"{p}: {why}", fg="yellow")
    sent = runner.http.counts
    if sent:
        click.echo("requests sent (cache hits not counted): "
                   + ", ".join(f"{k} {v}" for k, v in sorted(sent.items())))
    click.echo(f"\nstatus: {status}{' (partial)' if meta['partial'] else ''}")
    click.echo(f"written: {runner.folder}/log.csv, hits.csv, hits.jsonl, run.yaml"
               + (", linked.csv" if meta.get("linked_records") else ""))
    if status == "stopped":
        click.echo(f"resume with: dsearch resume {runner.folder.name}")


@main.command()
@click.argument("run_ref", required=False)
@click.option("--option", "-o", "options", multiple=True, metavar="PROVIDER.OPTION=VALUE",
              help="change a provider option from here on, e.g. -o openneuro.batch_papers=20")
@click.option("--quiet", "-q", is_flag=True)
@click.pass_context
def resume(ctx, run_ref, options, quiet):
    """Carry on a stopped run (default: the latest unfinished one)."""
    folder = _find_run(_cfg(ctx), run_ref, unfinished=True)
    _resume_options(folder, options)
    _go(Runner(_cfg(ctx), folder, quiet=quiet))


@main.command()
@click.argument("run_ref", required=False)
@click.pass_context
def stop(ctx, run_ref):
    """Ask a running run to stop after the requests in flight."""
    st = RunState(_find_run(_cfg(ctx), run_ref, unfinished=True))
    st.request("STOP")
    click.echo(f"stop requested: {st.folder}" + ("" if st.running_pid() else " (not running)"))


@main.command()
@click.argument("run_ref", required=False)
@click.pass_context
def cancel(ctx, run_ref):
    """Cancel a run for good, keeping what it got (outputs marked partial)."""
    cfg = _cfg(ctx)
    folder = _find_run(cfg, run_ref, unfinished=True)
    st = RunState(folder)
    if st.running_pid():
        st.request("CANCEL")
        click.echo(f"cancel requested: {folder}")
        return
    r = Runner(cfg, folder, quiet=True)
    st.set("status", "cancelled")
    output.write(st, r.search, r.reg, cfg)
    click.echo(f"cancelled: {folder} (outputs written from what was fetched)")


@main.command()
@click.argument("name", required=False)
@click.pass_context
def status(ctx, name):
    """Every run (or one search's runs): status and per-provider progress."""
    runs = [r for r in _runs(_cfg(ctx)) if not name or r.parent.name == name or r.name == name]
    if not runs:
        click.echo("no runs yet")
    for r in runs:
        st = RunState(r)
        pid = st.running_pid()
        click.secho(f"{r.parent.name}/{r.name}  {st.status}{f' (pid {pid})' if pid else ''}", bold=True)
        for p, d in st.summary().items():
            parts = []
            for stage in ("search", "deep"):
                if stage in d:
                    c = d[stage]
                    n = c["todo"] + c["done"] + c["failed"]
                    parts.append(f"{stage} {c['done']}/{n}" + (f" ({c['failed']} failed)" if c["failed"] else ""))
            parts.append(f"{d.get('records', 0)} records")
            line = f"  {p:<16} " + ", ".join(parts)
            click.echo(line)
            if d.get("error") and any(d.get(s, {}).get("failed") for s in ("search", "deep")):
                click.secho(f"  {'':<16} last error: {d['error'][:120]}", fg="yellow")
        st.close()


# ---------------------------------------------------------------- providers / check / keys

@main.command()
@click.option("--verbose", "-v", is_flag=True, help="also list each provider's options")
@click.pass_context
def providers(ctx, verbose):
    """List providers: kind, query syntax, keys."""
    cfg = _cfg(ctx)
    click.echo(f"{'name':<16} {'kind':<9} {'mode':<10} {'syntax':<10} {'deep':<5} keys")
    for n, cls in registry().items():
        keys = ", ".join(f"{k}{'' if cfg.key(k) else ' (unset)'}" for k in cls.keys) or "-"
        if cls.requires_key:
            keys += " [required]"
        off = "" if cfg.enabled(n) else "  (disabled in config)"
        click.echo(f"{n:<16} {cls.kind:<9} {cls.mode:<10} {cls.syntax.kind:<10} "
                   f"{'yes' if cls.has_deep() else '-':<5} {keys}{off}")
        if verbose and cls.options:
            for k, v in cls.options.items():
                click.echo(f"{'':<16}   option {k}: {v!r}")
    for n, err in load_errors().items():
        click.secho(f"{n:<16} FAILED TO LOAD: {err}", fg="red")


@main.command()
@click.option("--providers", "-p", multiple=True)
@click.pass_context
def check(ctx, providers):
    """Send one small query to each provider and report keys and reachability."""
    from concurrent.futures import ThreadPoolExecutor

    from .http import Http
    cfg = _cfg(ctx)
    reg = registry()
    names = [p for x in providers for p in x.split(",") if p] or [n for n in reg if cfg.enabled(n)]
    http = Http(None, cfg.contact, retries=2, timeout=30)
    click.echo(f"contact email: {'set' if cfg.contact else 'not set (DSEARCH_CONTACT_EMAIL)'}")

    def one(n):
        cls = reg[n]
        if cls.requires_key and not any(cfg.key(k) for k in cls.keys):
            return n, "yellow", f"needs a key: {', '.join(cls.keys)} ({cfg.key_source(cls.keys[0])})"
        try:
            prov = cls(http, cfg.keys_for(cls), cfg.provider_options(n), cfg.contact)
            msg = prov.check()
            used = [k for k in cls.keys if cfg.key(k)]
            return n, "green", msg + (f", key: {', '.join(used)}" if used else "")
        except Exception as e:
            return n, "red", f"{type(e).__name__}: {str(e)[:160]}"

    with ThreadPoolExecutor(8) as ex:
        for n, color, msg in ex.map(one, names):
            click.echo(f"{n:<16} ", nl=False)
            click.secho(msg, fg=color)


KEY_ALIASES = {
    "openalex": ["openalex"], "semanticscholar": ["semantic_scholar", "semanticscholar", "s2"],
    "ncbi": ["ncbi", "entrez", "pubmed"], "zenodo": ["zenodo"], "osf": ["osf"],
    "figshare": ["figshare"], "github": ["github", "gh_token"], "huggingface": ["huggingface", "hf_"],
    "core": ["core_api", "core_key"], "kaggle": ["kaggle"],
}


@main.group()
def keys():
    """Manage keys in config.yaml."""


@keys.command("list")
@click.pass_context
def keys_list(ctx):
    """Which keys are set and where they come from (never the values)."""
    cfg = _cfg(ctx)
    for k in sorted((cfg.raw.get("keys") or {})):
        click.echo(f"{k:<16} {'set' if cfg.key(k) else 'missing':<8} {cfg.key_source(k)}")


@keys.command("import")
@click.argument("path", type=click.Path(exists=True))
@click.option("--overwrite", is_flag=True, help="replace keys that are already set")
@click.pass_context
def keys_import(ctx, path, overwrite):
    """Copy matching API keys from another YAML config (e.g. PaperReferenceManager's)."""
    cfg = _cfg(ctx)
    if not cfg.path:
        raise click.ClickException("no config.yaml yet: copy config.example.yaml to config.yaml first")
    src = yaml.safe_load(Path(path).read_text()) or {}
    found = {}

    def walk(o, trail=""):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, f"{trail}.{k}" if trail else str(k))
        elif isinstance(o, str) and o.strip() and re.search(r"(key|token)$", trail, re.I):
            low = trail.lower()
            for name, aliases in KEY_ALIASES.items():
                if any(a in low for a in aliases):
                    found.setdefault(name, (trail, o.strip()))
    walk(src)
    text = cfg.path.read_text()
    changed = []
    for name, (where, value) in found.items():
        if cfg.key(name) and not overwrite:
            click.echo(f"{name:<16} kept (already set; --overwrite to replace)")
            continue
        line = re.compile(rf"^(\s+{re.escape(name)}:)[^\n#]*?(\s*#.*)?$", re.M)
        new = f'"{value}"'
        if line.search(text):
            text = line.sub(lambda m: f"{m.group(1)} {new}{m.group(2) or ''}", text, count=1)
        else:
            text = re.sub(r"^keys:\s*$", f"keys:\n  {name}: {new}", text, count=1, flags=re.M)
        changed.append(name)
        click.echo(f"{name:<16} imported from {where}")
    if changed:
        cfg.path.write_text(text)
    if not found:
        click.echo("no matching keys found")


@main.command()
@click.argument("name")
@click.option("--dir", "folder", default="searches", show_default=True)
def new(name, folder):
    """Write a commented search template: <dir>/<name>.search.yaml."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise click.ClickException("name: letters, digits, - and _ only")
    out = Path(folder) / f"{name}.search.yaml"
    if out.exists():
        raise click.ClickException(f"{out} exists")
    out.parent.mkdir(parents=True, exist_ok=True)
    tpl = resources.files("datasetsearcher").joinpath("templates/new.search.yaml").read_text()
    out.write_text(tpl.replace("NAME", name))
    click.echo(f"wrote {out}; edit it, then: dsearch plan {out}")


if __name__ == "__main__":
    main()
