import argparse

from . import config, export, fetch, normalize


def build_parser():
    parser = argparse.ArgumentParser(
        prog="ennu",
        description="Archive any Fandom wiki through its MediaWiki API and emit clean, sanitized data.",
    )
    parser.add_argument("--wiki", default="heroes", help="Fandom subdomain (e.g. pokemon) or full host")
    parser.add_argument("--name", help="Display name (default: derived from wiki)")
    parser.add_argument("--api-url", help="Full api.php URL (default: https://<wiki>.fandom.com/api.php)")
    parser.add_argument("--out", help="Output directory (default: ./data/<wiki>)")
    parser.add_argument("--cache", help="API cache directory")
    parser.add_argument("--limit", type=int, help="Cap the number of pages (useful for smoke tests)")
    parser.add_argument("--thumb-width", type=int, help="Max image thumbnail width (default: 960)")
    parser.add_argument("--workers", type=int, help="Concurrent media downloads (default: 8)")
    parser.add_argument("--delay", type=float, help="Seconds between API calls (default: 0.12)")
    parser.add_argument("--rules", help="JSON file mapping page kinds to category keywords")

    commands = parser.add_subparsers(dest="command", required=True)
    fetch_parser = commands.add_parser("fetch", help="Fetch raw API data into data/raw")
    fetch_parser.add_argument("steps", nargs="*", choices=list(fetch.STEPS) + ["all"], default=["all"])
    commands.add_parser("normalize", help="Build clean pages, indices and SQLite database")
    commands.add_parser("export", help="Build the static reference preview")
    commands.add_parser("all", help="fetch all + normalize + export + check")
    commands.add_parser("check", help="Verify the generated dataset")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    config.configure(
        wiki=args.wiki, out=args.out, name=args.name, api_url=args.api_url,
        limit=args.limit, cache=args.cache, thumb_width=args.thumb_width,
        workers=args.workers, delay=args.delay, rules=args.rules,
    )
    if args.command in ("fetch", "all"):
        fetch.main(args.steps if args.command == "fetch" else ["all"])
    if args.command in ("normalize", "all"):
        normalize.main()
    if args.command in ("export", "all"):
        export.main()
    if args.command in ("check", "all"):
        check()


def check():
    import sqlite3

    from .fetch import read_jsonl

    problems = []
    for name in ("pages_index.jsonl", "wikitext.jsonl", "html.jsonl", "imageinfo.jsonl", "media_manifest.jsonl"):
        path = config.RAW / name
        if not path.exists() or not path.read_text(encoding="utf-8").strip():
            problems.append(f"missing or empty: {path}")
    pages = read_jsonl(config.DATA / "pages.jsonl")
    indexes = read_jsonl(config.RAW / "pages_index.jsonl")
    if len(pages) != len(indexes):
        problems.append(f"page count mismatch: {len(pages)} vs {len(indexes)}")
    slugs = [page["slug"] for page in pages]
    if len(slugs) != len(set(slugs)):
        problems.append("duplicate page slugs")
    empty_sources = [p for p in pages if not p["body_html"] and not p["redirect_target"]]
    print(f"info: {len(empty_sources)} category-only stub page(s) with no body")
    for page in pages:
        for section in page["sections"]:
            if not section["html"].strip() and section["id"] != "lead":
                problems.append(f"empty section: {page['title']} / {section['title']}")
    db_path = config.DATA / config.DB_FILE
    if db_path.exists():
        conn = sqlite3.connect(db_path)
        count = conn.execute("SELECT count(*) FROM pages").fetchone()[0]
        if count != len(pages):
            problems.append(f"sqlite page count mismatch: {count} vs {len(pages)}")
        conn.close()
    for problem in problems[:40]:
        print("FAIL", problem)
    if problems:
        print(f"{len(problems)} problem(s) found")
        raise SystemExit(1)
    print(f"OK: {config.WIKI_NAME}: {len(pages)} pages checked")
