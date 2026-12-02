import html as html_module
import json
import re
import sqlite3
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from . import config
from .fetch import read_jsonl, write_json

BEHAVIOR_SWITCHES = (
    "__NOTOC__", "__NOEDITSECTION__", "__TOC__", "__FORCETOC__",
    "__NOGALLERY__", "__NEWSECTIONLINK__", "__NOCONTENTCONVERT__",
)
FORBIDDEN_TAGS = (
    "script", "style", "noscript", "iframe", "object", "embed", "form",
    "input", "button", "link", "meta", "svg", "math", "template",
)
FORBIDDEN_CLASSES = (
    "mw-editsection", "noprint", "fandom", "wikia", "ads", "advert",
    "social", "tracking", "printfooter", "mw-jump", "mw-empty-elt",
    "sticky-header", "site-header", "global-navigation", "toc", "toctitle",
)
KEEP_ATTRS = {"href", "src", "alt", "title", "width", "height", "class", "id", "colspan", "rowspan", "loading", "decoding"}
PI_CLASSES = {
    "pi-title": "infobox__title",
    "pi-header": "infobox__header",
    "pi-group": "infobox__group",
    "pi-data": "infobox__row",
    "pi-data-label": "infobox__label",
    "pi-data-value": "infobox__value",
    "pi-image": "infobox__image",
    "pi-image-thumbnail": "infobox__image-img",
}
FIELD_ALIASES = {
    "name": "name", "title": "name", "fullname": "full_name", "full name": "full_name",
    "nickname": "nicknames", "nicknames": "nicknames", "power": "powers", "powers": "powers",
    "ability": "powers", "gender": "gender", "age": "age", "status": "status",
    "occupation": "occupations", "occupations": "occupations", "residence": "residences",
    "residences": "residences", "relationships": "relationships", "family": "family",
    "first": "first_appearance", "first appearance": "first_appearance",
    "last": "last_appearance", "last appearance": "last_appearance",
    "actor": "actors", "actors": "actors", "birth": "birth", "image": "image",
    "count": "appearance_count", "affiliation": "affiliations",
}


def slug(title):
    return str(title).replace("\u00a0", " ").replace(" ", "_")


def title_key(title):
    return str(title).replace("\u00a0", " ").strip().lower()


def take_template(text, start):
    depth = 0
    i = start
    while i < len(text) - 1:
        if text[i] == "{" and text[i + 1] == "{":
            depth += 1
            i += 2
        elif text[i] == "}" and text[i + 1] == "}":
            depth -= 1
            i += 2
            if depth == 0:
                return text[start:i]
        else:
            i += 1
    return text[start:]


def split_template_fields(body):
    fields = []
    current = []
    curly = square = 0
    i = 0
    while i < len(body):
        pair = body[i:i + 2]
        char = body[i]
        if pair == "{{":
            curly += 1
            current.append(pair)
            i += 2
            continue
        if pair == "}}":
            curly = max(0, curly - 1)
            current.append(pair)
            i += 2
            continue
        if char == "[" and body[i:i + 2] == "[[":
            square += 1
            current.append("[[")
            i += 2
            continue
        if char == "]" and body[i:i + 2] == "]]":
            square = max(0, square - 1)
            current.append("]]")
            i += 2
            continue
        if char == "|" and curly == 0 and square == 0:
            fields.append("".join(current))
            current = []
            i += 1
            continue
        current.append(char)
        i += 1
    fields.append("".join(current))
    return fields


def wikitext_to_text(value):
    text = re.sub(r"\[\[(?:File|Image):[^\]]*\]\]", "", value, flags=re.I)
    text = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"\[\[([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</?(?:small|b|i|span|div|p)\b[^>]*>", "", text, flags=re.I)
    text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    text = text.replace("&nbsp;", " ").replace("\u00a0", " ")
    text = html_module.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def extract_links(value):
    links = []
    for match in re.finditer(r"\[\[([^\]|#]+)(?:\|[^\]]*)?\]\]", value):
        target = match.group(1).strip()
        if target.lower().startswith(("file:", "image:", "category:")):
            continue
        if target not in links:
            links.append(target)
    return links


def split_values(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return []
    values = []
    for line in lines:
        values.append(re.sub(r"^\*+\s*", "", line).strip())
    if len(values) == 1 and "<br" in values[0].lower():
        values = [v.strip() for v in re.split(r"<br\s*/?>", values[0], flags=re.I) if v.strip()]
    return values


def parse_infobox(wikitext):
    match = re.search(r"\{\{\s*(Infobox[_\s][A-Za-z_0-9]+)\s*", wikitext, re.I)
    if not match:
        return None
    body = take_template(wikitext, match.start())
    fields = split_template_fields(body[2:-2])
    raw_fields = {}
    for field in fields[1:]:
        if "=" not in field:
            continue
        key, value = field.split("=", 1)
        key = key.strip().lower().replace("_", " ")
        if key and key not in raw_fields:
            raw_fields[key] = value.strip()
    normalized = {}
    for key, value in raw_fields.items():
        canon = FIELD_ALIASES.get(key, re.sub(r"[^a-z0-9]+", "_", key).strip("_"))
        clean = wikitext_to_text(value)
        entry = {"raw": value, "text": clean, "links": extract_links(value)}
        if canon in ("nicknames", "occupations", "residences", "relationships", "powers", "actors"):
            entry["values"] = split_values(clean)
        if canon == "image":
            entry["filename"] = re.sub(r"^\[\[(?:File|Image):", "", value.strip(), flags=re.I).rstrip("]").split("|")[0].strip()
        if canon in normalized:
            existing = normalized[canon]
            if not isinstance(existing, list):
                normalized[canon] = [existing]
            normalized[canon].append(entry)
        else:
            normalized[canon] = entry
    return {"template": match.group(1).strip(), "fields": raw_fields, "normalized": normalized}


def clean_wikitext(wikitext):
    artifacts = []
    text = wikitext
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    for switch in BEHAVIOR_SWITCHES:
        if switch in text:
            artifacts.append(switch.strip("_").lower())
        text = text.replace(switch, "")
    fandom_only = [
        r"<mainpage-(?:left|right)column-(?:start|end)\s*/?>",
        r"\{\{\s*Heading\s*\|[^}]*\}\}",
        r"\{\{\s*:[^}]*\}\}",
    ]
    for pattern in fandom_only:
        found = re.findall(pattern, text, flags=re.I)
        if found:
            artifacts.extend("fandom-template" for _ in found)
        text = re.sub(pattern, "", text, flags=re.I)
    before = text
    text = re.sub(r"\[\[Category:[^\]]*\]\]", "", text, flags=re.I)
    if before != text:
        artifacts.append("category-tag")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text, artifacts


def file_name_from_url(url):
    path = unquote(urlsplit(url).path)
    match = re.search(r"/images/[^/]+/[^/]+/([^/]+)", path)
    if match:
        return "File:" + match.group(1).replace("_", " ")
    name = path.rsplit("/", 1)[-1]
    return "File:" + name if name else None


def sanitize_html(raw_html, media_by_title):
    soup = BeautifulSoup(raw_html or "", "html.parser")
    report = {"comments": 0, "tags": 0, "attrs": 0, "classes": 0, "links_rewritten": 0, "images_localized": 0, "images_missing": 0, "images_dropped": 0}

    for node in list(soup.find_all(string=lambda value: isinstance(value, Comment))):
        node.extract()
        report["comments"] += 1

    for tag_name in FORBIDDEN_TAGS:
        for tag in list(soup.find_all(tag_name)):
            if getattr(tag, "decomposed", False):
                continue
            tag.decompose()
            report["tags"] += 1

    for tag in list(soup.find_all(True)):
        if getattr(tag, "decomposed", False) or tag.attrs is None:
            continue
        classes = [c for c in (tag.get("class") or []) if isinstance(c, str)]
        lowered = {c.lower() for c in classes}
        if any(low == bad or low.startswith(bad + "-") or low.startswith(bad + "_") for low in lowered for bad in FORBIDDEN_CLASSES):
            tag.decompose()
            report["tags"] += 1
            continue
        if "lightbox" in lowered or "image-thumbnail" in lowered:
            if tag.name == "a":
                tag.name = "span"
                tag.attrs = {"class": "image-link"}
                classes = ["image-link"]
        mapped = []
        for c in classes:
            if c in PI_CLASSES:
                mapped.append(PI_CLASSES[c])
                report["classes"] += 1
            elif c.startswith("mw-") or c.startswith("pi-"):
                report["classes"] += 1
            elif c.startswith(("fandom", "wikia", "ads-")):
                report["classes"] += 1
            else:
                mapped.append(c)
        if tag.name == "aside" and "portable-infobox" in lowered:
            mapped = ["infobox"] + [c for c in mapped if c not in ("portable-infobox",)]
        if tag.name in ("table",) and "wikitable" not in lowered:
            mapped.append("wiki-table")
        if "gallery" in lowered:
            mapped.append("gallery")

        for attr in list(tag.attrs):
            if attr == "data-src" and tag.name == "img":
                continue
            if attr not in KEEP_ATTRS or attr.startswith("data-"):
                del tag.attrs[attr]
                report["attrs"] += 1
        if classes:
            if mapped:
                tag["class"] = list(dict.fromkeys(mapped))
            elif "class" in tag.attrs:
                del tag.attrs["class"]

    for span in list(soup.find_all("span", class_="mw-headline")):
        parent = span.parent
        anchor = span.get("id")
        span.replace_with(NavigableString(span.get_text()))
        if parent and parent.name in ("h1", "h2", "h3", "h4", "h5", "h6") and anchor:
            parent["id"] = anchor

    for tag in soup.find_all("a"):
        href = tag.get("href", "")
        if not href:
            continue
        if href.startswith(config.WIKI_BASE):
            tag["href"] = "/wiki/" + href[len(config.WIKI_BASE):]
            report["links_rewritten"] += 1
        elif urlsplit(href).netloc == config.SERVER_NETLOC and href.startswith("/wiki/"):
            report["links_rewritten"] += 1
        elif urlsplit(href).netloc.endswith(("fandom.com", "wikia.com", "nocookie.net")):
            tag.replace_with(NavigableString(tag.get_text()))
            report["links_rewritten"] += 1
        elif urlsplit(href).scheme in ("http", "https"):
            tag["rel"] = "external nofollow"
            tag["target"] = "_blank"

    for tag in soup.find_all("img"):
        source = tag.get("src", "")
        if source.startswith("data:"):
            real = tag.attrs.pop("data-src", None)
            if real:
                tag["src"] = real
        tag.attrs.pop("data-src", None)
        classes = [c for c in (tag.get("class") or []) if c not in ("lazyload", "lazyload-lazy")]
        tag["class"] = classes
        tag["loading"] = "lazy"
        tag["decoding"] = "async"
        filename = file_name_from_url(tag.get("src", ""))
        record = media_by_title.get(filename) if filename else None
        if record and record.get("path"):
            tag["src"] = "/" + record["path"]
            report["images_localized"] += 1
        else:
            if filename and not filename.lower().endswith((".svg", ".gif")):
                report["images_missing"] += 1
            if urlsplit(tag.get("src", "")).scheme in ("http", "https"):
                tag.decompose()
                report["images_dropped"] += 1

    for tag in list(soup.find_all(["p", "div", "span", "li"])):
        if not tag.get_text(strip=True) and not tag.find(["img", "table", "figure", "ul", "ol"]):
            tag.decompose()

    body = "".join(str(node) for node in soup.contents).strip()
    text = re.sub(r"[ \t]+", " ", soup.get_text(" ", strip=True))
    return body, text, report


def build_sections(body_html, api_sections):
    soup = BeautifulSoup(body_html, "html.parser")
    top = list(soup.contents)
    if len(top) == 1 and isinstance(top[0], Tag) and top[0].name == "div":
        top = list(top[0].contents)
    meta = {item.get("line", "").strip(): item for item in (api_sections or [])}
    sections = []
    current = {"id": "lead", "level": 1, "title": "Introduction", "html": ""}
    for node in top:
        if isinstance(node, Tag) and node.name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            if current["html"].strip() or current["id"] == "lead":
                sections.append(current)
            title = node.get_text(" ", strip=True)
            info = meta.get(title, {})
            current = {
                "id": node.get("id") or info.get("anchor") or f"sec-{len(sections) + 1}",
                "level": int(node.name[1]),
                "title": title,
                "number": info.get("number", ""),
                "html": "",
            }
        else:
            current["html"] += str(node)
    if current["html"].strip() or current["id"] == "lead":
        sections.append(current)
    return sections


def extract_summary(body_html):
    soup = BeautifulSoup(body_html, "html.parser")
    unwanted = []
    for tag in soup.find_all(["aside", "div", "nav", "table"]):
        classes = " ".join(tag.get("class") or [])
        if any(word in classes for word in ("infobox", "toc", "gallery", "navbox", "reflist")):
            unwanted.append(tag)
    for tag in unwanted:
        tag.decompose()
    text = soup.get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", text)
    return text[:800]


def classify(title, categories, templates):
    cats = [c.lower() for c in categories]
    tpls = [t.lower().replace("_", " ") for t in templates]
    tpl_blob = " ".join(tpls)
    if "infobox character" in tpl_blob or "charportal" in tpl_blob or "charnav" in tpl_blob or "character box" in tpl_blob:
        return "character"
    if "infobox power" in tpl_blob:
        return "ability"
    if "infobox episode" in tpl_blob:
        return "episode"
    if "infobox actor" in tpl_blob or "infobox cast" in tpl_blob:
        return "person"
    if "infobox event" in tpl_blob:
        return "event"
    blob = " ".join(cats)
    for kind, keywords in config.RULES.items():
        if any(keyword in blob for keyword in keywords):
            return kind
    return "other"


def build_pages():
    indexes = {p["pageid"]: p for p in read_jsonl(config.RAW / "pages_index.jsonl")}
    wikitext = {p["pageid"]: p for p in read_jsonl(config.RAW / "wikitext.jsonl")}
    htmls = {p["pageid"]: p for p in read_jsonl(config.RAW / "html.jsonl")}
    categories = defaultdict(list)
    links = defaultdict(list)
    images = defaultdict(list)
    templates = defaultdict(list)
    for name, target in (("categories", categories), ("links", links), ("images", images), ("templates", templates)):
        key = "categories" if name == "categories" else name
        for record in read_jsonl(config.RAW / f"{name}.jsonl"):
            target[record["pageid"]] = [item["title"] for item in record.get(key, [])]
    redirects = {r["pageid"]: r.get("target") for r in read_jsonl(config.RAW / "redirects.jsonl")}
    media_by_title = {}
    for record in read_jsonl(config.RAW / "media_manifest.jsonl"):
        media_by_title[record["title"]] = record
    for record in read_jsonl(config.RAW / "imageinfo.jsonl"):
        media_by_title.setdefault(record["title"], record)

    title_to_id = {title_key(p["title"]): pid for pid, p in indexes.items()}
    for target in redirects.values():
        if target and title_key(target) not in title_to_id:
            title_to_id[title_key(target)] = None

    pages = []
    seen_slugs = set()
    report = {"comments": 0, "tags": 0, "attrs": 0, "classes": 0, "links_rewritten": 0, "images_localized": 0, "images_missing": 0, "images_dropped": 0}
    for pageid, index in indexes.items():
        title = str(index["title"]).replace("\u00a0", " ")
        source = wikitext.get(pageid, {})
        parsed = htmls.get(pageid, {})
        raw_text = source.get("content", "")
        cleaned_text, artifacts = clean_wikitext(raw_text)
        cats = [c.split(":", 1)[-1] for c in categories.get(pageid, [])]
        tpls = [t.split(":", 1)[-1] for t in templates.get(pageid, [])]
        body, plain, clean_report = sanitize_html(parsed.get("html", ""), media_by_title)
        for key in report:
            report[key] += clean_report.get(key, 0)
        sections = build_sections(body, parsed.get("sections", []))
        first_paragraph = extract_summary(body)
        infobox = parse_infobox(raw_text)
        base_slug = slug(title)
        final_slug = base_slug if base_slug not in seen_slugs else f"{base_slug}-{pageid}"
        seen_slugs.add(final_slug)
        resolved_links = []
        for link in links.get(pageid, []):
            target_id = title_to_id.get(title_key(link))
            resolved_links.append({"title": link, "pageid": target_id, "slug": slug(link)})
        page_images = []
        for image_title in images.get(pageid, []):
            record = media_by_title.get(image_title, {})
            page_images.append({
                "title": image_title,
                "path": "/" + record["path"] if record.get("path") else None,
                "width": record.get("width"),
                "height": record.get("height"),
                "mime": record.get("mime"),
            })
        pages.append({
            "pageid": pageid,
            "title": title,
            "slug": final_slug,
            "route": "/wiki/" + final_slug,
            "namespace": index.get("ns", 0),
            "revision_id": source.get("revid"),
            "updated_at": source.get("timestamp"),
            "redirect_target": redirects.get(pageid),
            "kind": classify(title, cats, tpls),
            "summary": first_paragraph,
            "body_html": body,
            "sections": sections,
            "plain_text": plain,
            "wikitext": cleaned_text,
            "infobox": infobox,
            "categories": sorted(set(cats)),
            "links": resolved_links,
            "template_names": sorted(set(tpls)),
            "images": page_images,
            "cleaning": {"artifacts": artifacts, **clean_report},
            "source_url": config.WIKI_BASE + slug(title),
        })
    id_to_slug = {p["pageid"]: p["slug"] for p in pages}
    for page in pages:
        for link in page["links"]:
            if link["pageid"] in id_to_slug:
                link["slug"] = id_to_slug[link["pageid"]]
    pages.sort(key=lambda p: p["title"].lower())
    return pages, report


def build_indices(pages):
    titles = {}
    for page in pages:
        entry = {
            "pageid": page["pageid"], "title": page["title"], "kind": page["kind"],
            "redirect_target": page["redirect_target"], "route": page["route"],
        }
        titles[page["slug"]] = entry
        titles.setdefault(title_key(page["title"]), entry)
    categories = defaultdict(list)
    graph = {str(p["pageid"]): {"out": [], "in": []} for p in pages}
    for page in pages:
        for category in page["categories"]:
            categories[category].append(page["pageid"])
        for link in page["links"]:
            if link["pageid"] is not None:
                graph[str(page["pageid"])]["out"].append(link["pageid"])
                graph[str(link["pageid"])]["in"].append(page["pageid"])
    return titles, dict(categories), graph


def build_sqlite(pages, titles, categories, graph, media, manifest):
    db_path = config.DATA / config.DB_FILE
    db_path.unlink(missing_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("""
        CREATE TABLE pages (
            pageid INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            slug TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            revision_id INTEGER,
            updated_at TEXT,
            redirect_target TEXT,
            summary TEXT,
            infobox TEXT,
            body_html TEXT,
            wikitext TEXT,
            categories TEXT,
            images TEXT,
            template_names TEXT,
            source_url TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE sections (
            pageid INTEGER NOT NULL, position INTEGER NOT NULL, anchor TEXT NOT NULL,
            level INTEGER NOT NULL, title TEXT NOT NULL, html TEXT NOT NULL,
            PRIMARY KEY (pageid, position)
        )
    """)
    conn.execute("CREATE TABLE categories (name TEXT NOT NULL, pageid INTEGER NOT NULL, PRIMARY KEY (name, pageid))")
    conn.execute("CREATE TABLE links (from_id INTEGER NOT NULL, to_id INTEGER NOT NULL, PRIMARY KEY (from_id, to_id))")
    conn.execute("""
        CREATE TABLE media (
            filename TEXT PRIMARY KEY, path TEXT, bytes INTEGER, sha256 TEXT,
            mime TEXT, width INTEGER, height INTEGER, source_url TEXT, license TEXT
        )
    """)
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("CREATE VIRTUAL TABLE search USING fts5(title, summary, body, pageid UNINDEXED, tokenize='unicode61')")
    conn.executemany("""
        INSERT INTO pages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, [
        (p["pageid"], p["title"], p["slug"], p["kind"], p["revision_id"], p["updated_at"],
         p["redirect_target"], p["summary"], json.dumps(p["infobox"], ensure_ascii=False),
         p["body_html"], p["wikitext"], json.dumps(p["categories"], ensure_ascii=False),
         json.dumps(p["images"], ensure_ascii=False), json.dumps(p["template_names"], ensure_ascii=False),
         p["source_url"])
        for p in pages
    ])
    conn.executemany("INSERT INTO sections VALUES (?,?,?,?,?,?)", [
        (p["pageid"], position, section["id"], section["level"], section["title"], section["html"])
        for p in pages for position, section in enumerate(p["sections"])
    ])
    conn.executemany("INSERT INTO categories VALUES (?,?)", [
        (name, pageid) for name, ids in categories.items() for pageid in ids
    ])
    conn.executemany("INSERT OR IGNORE INTO links VALUES (?,?)", [
        (int(from_id), to_id) for from_id, graph_entry in graph.items() for to_id in graph_entry["out"]
    ])
    conn.executemany("INSERT OR REPLACE INTO media VALUES (?,?,?,?,?,?,?,?,?)", [
        (m["title"], m["path"], m["bytes"], m["sha256"], m["mime"], m["width"],
         m["height"], m["source_url"], m["license"]) for m in media
    ])
    conn.executemany("INSERT INTO search VALUES (?,?,?,?)", [
        (p["title"], p["summary"], p["plain_text"][:6000], p["pageid"]) for p in pages
    ])
    conn.executemany("INSERT INTO meta VALUES (?,?)", [(key, json.dumps(value)) for key, value in manifest.items()])
    conn.commit()
    conn.execute("CREATE INDEX pages_kind ON pages(kind)")
    conn.execute("CREATE INDEX pages_title ON pages(title COLLATE NOCASE)")
    conn.execute("CREATE INDEX links_to ON links(to_id)")
    conn.commit()
    conn.close()


def main():
    config.INDEX.mkdir(parents=True, exist_ok=True)
    config.DATA.mkdir(parents=True, exist_ok=True)
    pages, report = build_pages()
    media = read_jsonl(config.RAW / "media_manifest.jsonl")
    titles, categories, graph = build_indices(pages)
    siteinfo = json.loads((config.RAW / "siteinfo.json").read_text(encoding="utf-8")) if (config.RAW / "siteinfo.json").exists() else {}
    manifest = {
        "source": config.API_URL,
        "wiki": f"{config.WIKI_NAME} ({config.SERVER_NETLOC})",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "page_count": len(pages),
        "media_count": len(media),
        "statistics": siteinfo.get("statistics", {}),
        "cleaning": report,
    }
    with (config.DATA / "pages.jsonl").open("w", encoding="utf-8") as handle:
        for page in pages:
            handle.write(json.dumps(page, ensure_ascii=False, separators=(",", ":")) + "\n")
    write_json(config.INDEX / "titles.json", titles)
    write_json(config.INDEX / "categories.json", categories)
    write_json(config.INDEX / "graph.json", graph)
    write_json(config.INDEX / "manifest.json", manifest)
    write_json(config.DATA / "manifest.json", manifest)
    build_sqlite(pages, titles, categories, graph, media, manifest)
    counts = defaultdict(int)
    for page in pages:
        counts[page["kind"]] += 1
    print(f"pages: {len(pages)} | media: {len(media)} | kinds: {dict(sorted(counts.items()))}")
    print(f"cleaning: {report}")
