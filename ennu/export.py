import html
import json
from collections import defaultdict
from pathlib import Path

from . import config
from .fetch import read_jsonl

CSS = """
:root{color-scheme:light;--bg:#fbfaf7;--fg:#202124;--muted:#666;--line:#ddd;--accent:#8a1c1c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 system-ui,sans-serif}
header,main,footer{max-width:60rem;margin:0 auto;padding:1rem}header{border-bottom:1px solid var(--line)}
a{color:var(--accent)}a:hover{text-decoration:none}.badge{background:#eee;border-radius:4px;padding:.1rem .4rem;font-size:.75rem;color:#555}
nav.toc{background:#fff;border:1px solid var(--line);padding:1rem;margin:1rem 0;border-radius:6px}nav.toc ul{columns:2}
.infobox{float:right;width:20rem;margin:0 0 1rem 1rem;border:1px solid var(--line);background:#fff;border-radius:6px}
.infobox__title{background:#f1e9e9;margin:0;padding:.6rem;font-size:1.1rem}
.infobox__header{background:#f6f6f6;margin:0;padding:.4rem .6rem;font-size:.8rem;text-transform:uppercase;letter-spacing:.05em}
.infobox__row{padding:.35rem .6rem;border-top:1px solid #eee}.infobox__label{font-weight:600;font-size:.8rem;color:#555}
.infobox__value{font-size:.9rem}.infobox__image img{max-width:100%;height:auto;display:block;margin:auto}
table{border-collapse:collapse;width:auto;max-width:100%}th,td{border:1px solid var(--line);padding:.3rem .5rem}
.gallery{display:flex;flex-wrap:wrap;gap:.5rem;clear:both}.gallery>div{max-width:10rem}
img{max-width:100%;height:auto}figure{margin:.5rem 0}.mw-headline{scroll-margin-top:1rem}
footer{border-top:1px solid var(--line);font-size:.85rem;color:var(--muted);padding:2rem 1rem}
ul.links{columns:2;padding-left:1.2rem}h1,h2,h3{line-height:1.3;scroll-margin-top:1rem}h2{margin-top:2rem;border-bottom:1px solid var(--line)}
@media(max-width:800px){.infobox{float:none;width:auto}nav.toc ul,ul.links{columns:1}}
"""


def esc(value):
    return html.escape(str(value or ""), quote=True)


def filename(slug):
    return str(slug).replace("/", "__").replace("\\", "__") + ".html"


def render_toc(sections):
    links = [f'<li><a href="#{esc(s["id"])}">{esc(s["title"])}</a></li>' for s in sections if s["id"] != "lead"]
    if not links:
        return ""
    return '<nav class="toc"><strong>Contents</strong><ul>' + "".join(links) + "</ul></nav>"


def render_page(page, backlinks, out_dir, by_title):
    parts = [
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">",
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">",
        f"<title>{esc(page['title'])} — {esc(config.WIKI_NAME)} (clean reference)</title>",
        f"<style>{CSS}</style></head><body>",
        f"<header><a href=\"index.html\">{esc(config.WIKI_NAME)}</a> · ",
        f"<span class=\"badge\">{esc(page['kind'])}</span> · {esc(page['pageid'])}</header><main>",
        f"<h1>{esc(page['title'])}</h1>",
    ]
    if page["redirect_target"]:
        target = by_title.get(page["redirect_target"])
        if target:
            parts.append(f"<p>Redirects to <a href=\"{esc(filename(target['slug']))}\">{esc(page['redirect_target'])}</a>.</p>")
        else:
            parts.append(f"<p>Redirects to {esc(page['redirect_target'])}.</p>")
    if page["summary"]:
        parts.append(f"<p class=\"summary\">{esc(page['summary'])}</p>")
    parts.append(render_toc(page["sections"]))
    for section in page["sections"]:
        if section["id"] != "lead":
            parts.append(f"<h{section['level']} id=\"{esc(section['id'])}\">{esc(section['title'])}</h{section['level']}>")
        parts.append(section["html"])
    if page["categories"]:
        parts.append("<h2>Categories</h2><ul class=\"links\">")
        parts.extend(f"<li>{esc(c)}</li>" for c in page["categories"])
        parts.append("</ul>")
    if backlinks:
        parts.append(f"<h2>Linked from ({len(backlinks)})</h2><ul class=\"links\">")
        for backlink in backlinks[:40]:
            source = by_title.get(backlink)
            if source:
                parts.append(f"<li><a href=\"{esc(filename(source['slug']))}\">{esc(backlink)}</a></li>")
            else:
                parts.append(f"<li>{esc(backlink)}</li>")
        parts.append("</ul>")
    parts.append(f"</main><footer>Clean reference render · source: {esc(page['source_url'])}</footer></body></html>")
    (out_dir / filename(page["slug"])).write_text("".join(parts), encoding="utf-8")


def render_index(pages, out_dir):
    groups = defaultdict(list)
    for page in pages:
        groups[page["kind"]].append(page)
    parts = [
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">",
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">",
        f"<title>{esc(config.WIKI_NAME)} — clean reference index</title><style>{CSS}</style></head><body>",
        f"<header>{esc(config.WIKI_NAME)} — clean reference build</header><main>",
        f"<h1>{len(pages)} pages</h1>",
    ]
    for kind in sorted(groups):
        parts.append(f"<h2>{esc(kind)} <span class=\"badge\">{len(groups[kind])}</span></h2><ul class=\"links\">")
        parts.extend(f"<li><a href=\"{esc(filename(p['slug']))}\">{esc(p['title'])}</a></li>" for p in groups[kind])
        parts.append("</ul>")
    parts.append("</main></body></html>")
    (out_dir / "index.html").write_text("".join(parts), encoding="utf-8")


def main():
    out_dir = config.EXPORT / "preview"
    out_dir.mkdir(parents=True, exist_ok=True)
    pages = [json.loads(line) for line in (config.DATA / "pages.jsonl").read_text(encoding="utf-8").splitlines() if line]
    by_title = {page["title"]: page for page in pages}
    backlinks = defaultdict(list)
    for page in pages:
        for link in page["links"]:
            if link["pageid"] is not None:
                backlinks[link["title"]].append(page["title"])
    for page in pages:
        render_page(page, backlinks.get(page["title"], []), out_dir, by_title)
    render_index(pages, out_dir)
    print(f"wrote {len(pages)} reference pages to {out_dir}")
