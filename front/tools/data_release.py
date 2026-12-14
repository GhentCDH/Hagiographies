#!/usr/bin/env python3
"""Publish a versioned data release to the data repository.

    just data_release 0.1.0                 # from PRD (PG_DATABASE_URL_PRD)
    just data_release 0.1.0 --source qas    # from QAS (PG_DATABASE_URL), for testing
    just data_release 0.1.0 --no-push       # build and commit locally, push nothing

Steps, all in a temporary directory (front/dist and data/ are not touched):

1. Checks: X.Y.Z version equal to front/app/dataset.js, clean code tree, tag
   vX.Y.Z not yet in the data repository.
2. Dataflow (Docker) exports the PostgreSQL ``public`` schema to SQLite. It only
   reads from the database.
3. compose.py --release --doi-pending --html-dir docs builds the public
   hagiographies.sqlite, docs/hagiographies.html (+ docs/index.html redirect and
   docs/.nojekyll for GitHub Pages), SHA256SUMS, README.md and README.txt.
4. The data repository is cloned, the files are copied in, CHANGELOG.md
   gets an entry (source database, migration level, code commit, row counts),
   then commit "Release vX.Y.Z", annotated tag vX.Y.Z, push, GitHub release.

Needs on the host: docker, git, gh, psql and uv. The source database must be
reachable (VPN). Python 3 standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FRONT = ROOT / "front"
DATAFLOW_IMAGE = "ghcr.io/ghentcdh/dataflow:v0.1.0"
DEFAULT_REPO = "GhentCDH/fluid-hagiographies"
SOURCES = {"prd": "PG_DATABASE_URL_PRD", "qas": "PG_DATABASE_URL"}
HTML_DIR = "docs"  # GitHub Pages folder of the data repository
FILES = ["hagiographies.sqlite", f"{HTML_DIR}/hagiographies.html", f"{HTML_DIR}/index.html",
         f"{HTML_DIR}/.nojekyll", "SHA256SUMS", "README.md", "README.txt"]
ASSETS = ["hagiographies.sqlite", f"{HTML_DIR}/hagiographies.html", "SHA256SUMS", "README.md", "README.txt"]
OBSOLETE = ["hagiographies.html"]  # released at the root up to v0.1.0
COUNT_TABLES = ["text", "manuscript", "codex", "edition", "publication", "codex_link"]


def die(msg: str) -> None:
    print(f"data_release: {msg}", file=sys.stderr)
    sys.exit(1)


def run(cmd: list[str], *, cwd: Path | None = None, capture: bool = False, env: dict | None = None) -> str:
    shown = " ".join(re.sub(r"postgres(ql)?://[^@]+@", "postgresql://***@", c) for c in cmd)
    print(f"  $ {shown}")
    res = subprocess.run(cmd, cwd=cwd, text=True, env=env,
                         stdout=subprocess.PIPE if capture else None)
    if res.returncode != 0:
        die(f"command failed ({res.returncode}): {shown}")
    return (res.stdout or "").strip()


def psql_bin() -> str:
    # The Homebrew default psql is v14; libpq's matches the PostgreSQL 17 servers.
    for cand in ("/opt/homebrew/opt/libpq/bin/psql", shutil.which("psql")):
        if cand and Path(cand).exists():
            return cand
    die("psql not found")
    return ""


def query(dsn: str, sql: str) -> str:
    res = subprocess.run([psql_bin(), dsn, "-XqtA", "-v", "ON_ERROR_STOP=1", "-c", sql],
                         text=True, capture_output=True)
    if res.returncode != 0:
        die(f"query failed: {res.stderr.strip()}")
    return res.stdout.strip()


def dataset_version() -> str:
    text = (FRONT / "app" / "dataset.js").read_text(encoding="utf-8")
    m = re.search(r'^\s*version:\s*"([^"]*)"', text, re.M)
    return m.group(1) if m else ""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("version", help="release version X.Y.Z; must equal front/app/dataset.js")
    ap.add_argument("--source", choices=sorted(SOURCES), default="prd", help="database to export (default prd)")
    ap.add_argument("--repo", default=DEFAULT_REPO, help=f"data repository (default {DEFAULT_REPO})")
    ap.add_argument("--no-push", action="store_true", help="commit and tag locally only; keep the work directory")
    ap.add_argument("--no-github-release", action="store_true", help="push the tag but create no GitHub release")
    ap.add_argument("--note", action="append", default=[], help="a change to list in CHANGELOG.md (repeatable)")
    args = ap.parse_args()

    version, tag = args.version, f"v{args.version}"
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        die(f"version must be X.Y.Z, got {version!r}")
    if dataset_version() != version:
        die(f'front/app/dataset.js has version "{dataset_version()}"; set it to "{version}" and commit first')
    if run(["git", "status", "--porcelain"], cwd=ROOT, capture=True):
        die("the code tree is dirty; commit first (the release records the code commit)")
    dsn = os.environ.get(SOURCES[args.source], "")
    if not dsn:
        die(f"{SOURCES[args.source]} is not set (set -a && source .env)")
    code_commit = run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture=True)
    code_branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT, capture=True)
    repo_url = f"git@github.com:{args.repo}.git"

    print(f"[1/5] checks: {tag} from {args.source.upper()}, code {code_commit[:7]} ({code_branch})")
    if run(["git", "ls-remote", "--tags", repo_url, f"refs/tags/{tag}"], capture=True):
        die(f"tag {tag} already exists in {args.repo}")
    migrations = query(dsn, "select max(version) || ' (' || count(*) || ' applied)' from hagio_admin.schema_migration")
    pending = sorted(p.stem.split("_", 1)[0] for p in (ROOT / "db" / "migrations").glob("*.sql")
                     if p.stem.split("_", 1)[0] > migrations.split(" ")[0])
    counts = {t: query(dsn, f"select count(*) from public.{t}") for t in COUNT_TABLES}
    print(f"  migration level {migrations}; not applied: {', '.join(pending) or 'none'}")

    work = Path(tempfile.mkdtemp(prefix=f"hagio-release-{version}-"))
    (work / "cfg").mkdir()
    (work / "out").mkdir()
    try:
        print(f"[2/5] export {args.source.upper()} → SQLite (Dataflow, read-only) in {work}")
        cfg = json.loads((ROOT / "dataflow" / "config.json").read_text(encoding="utf-8"))
        cfg["source"]["dsn"] = dsn
        cfg["target"]["path"] = "/out/hagiographies_full_export.sqlite"
        cfg_path = work / "cfg" / "config.json"
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        cfg_path.chmod(0o600)
        run(["docker", "run", "--rm", "-v", f"{work / 'cfg'}:/data", "-v", f"{work / 'out'}:/out",
             DATAFLOW_IMAGE, "run", "--config", "/data/config.json"])
        cfg_path.unlink()  # holds the DSN
        export = work / "out" / "hagiographies_full_export.sqlite"
        if not export.is_file():
            die("Dataflow wrote no SQLite file")

        print("[3/5] compose the deposit (compose.py --release --doi-pending)")
        dist = work / "dist"
        run(["uv", "run", "--no-project", "python", str(FRONT / "tools" / "compose.py"),
             "--db", str(export), "--out", str(dist), "--release", "--doi-pending",
             "--html-dir", HTML_DIR], cwd=ROOT)
        for f in FILES:
            if not (dist / f).is_file():
                die(f"compose.py did not write {f}")

        print(f"[4/5] commit to {args.repo}")
        repo = work / "repo"
        run(["git", "clone", "--quiet", repo_url, str(repo)])
        if not run(["git", "branch", "--show-current"], cwd=repo, capture=True):
            run(["git", "checkout", "--quiet", "-b", "main"], cwd=repo)
        for f in OBSOLETE:
            if (repo / f).exists():
                run(["git", "rm", "--quiet", f], cwd=repo)
        for f in FILES:
            (repo / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dist / f, repo / f)
        sha = dict(reversed(line.split()) for line in (dist / "SHA256SUMS").read_text().splitlines())
        today = dt.date.today().isoformat()
        entry = "\n".join([
            f"## {tag} ({today})",
            "",
            f"- Source: {args.source.upper()} PostgreSQL database, `public` schema, migration level {migrations}"
            + (f"; migrations {', '.join(pending)} not yet applied there" if pending else ""),
            f"- Code: GhentCDH/Hagiographies `{code_commit[:7]}` ({code_branch}); Dataflow `{DATAFLOW_IMAGE.split(':')[-1]}`",
            "- Rows: " + ", ".join(f"{t} {n}" for t, n in counts.items()),
            f"- sha256: `hagiographies.sqlite` {sha['hagiographies.sqlite']}",
            f"- sha256: `{HTML_DIR}/hagiographies.html` {sha[f'{HTML_DIR}/hagiographies.html']}",
            "- DOI: to be assigned (Zenodo)",
            *(["", "Changes:", ""] + [f"- {n}" for n in args.note] if args.note else []),
            "",
        ])
        changelog = repo / "CHANGELOG.md"
        old = changelog.read_text(encoding="utf-8") if changelog.exists() else ""
        body = old.split("\n", 2)[2] if old.startswith("# Changelog\n") else old
        changelog.write_text(f"# Changelog\n\n{entry}\n{body.lstrip()}", encoding="utf-8")
        run(["git", "add", *FILES, "CHANGELOG.md"], cwd=repo)
        run(["git", "commit", "--quiet", "-m", f"Release {tag}",
             "-m", f"Exported from {args.source.upper()} (migration level {migrations}) "
                   f"with GhentCDH/Hagiographies {code_commit[:7]}."], cwd=repo)
        run(["git", "tag", "-a", tag, "-m", f"Database of Fluid Hagiographies {tag}"], cwd=repo)

        if args.no_push:
            print(f"[5/5] --no-push: nothing pushed; inspect {repo}")
            return
        print(f"[5/5] push {tag}")
        run(["git", "push", "--quiet", "--follow-tags", "origin", "HEAD:main"], cwd=repo)
        if not args.no_github_release:
            notes = entry.split("\n", 2)[2]
            run(["gh", "release", "create", tag, "--repo", args.repo, "--title", f"{tag}",
                 "--notes", notes, *[str(dist / f) for f in ASSETS]])
        print(f"done: https://github.com/{args.repo}/releases/tag/{tag}")
        shutil.rmtree(work, ignore_errors=True)
    except SystemExit:
        print(f"data_release: work directory kept: {work}", file=sys.stderr)
        raise


if __name__ == "__main__":
    main()
