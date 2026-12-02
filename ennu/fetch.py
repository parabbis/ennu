import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import config
from .api import ApiError, Client


def read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    out = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def append_jsonl(path, record):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")


def write_json(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def batches(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def title_set(path, key):
    return {str(record[key]) for record in read_jsonl(path)}


def fetch_siteinfo(client):
    data = client.get({
        "action": "query",
        "meta": "siteinfo",
        "siprop": "general|statistics|namespaces",
        "format": "json",
        "formatversion": 2,
    }, cache_name="siteinfo")
    query = data["query"]
    write_json(config.RAW / "siteinfo.json", query)
    general = query.get("general", {})
    server = general.get("server")
    articlepath = general.get("articlepath", "/wiki/$1")
    if server:
        config.SERVER = server
        config.SERVER_NETLOC = server.split("://", 1)[-1].rstrip("/")
        config.WIKI_BASE = server + articlepath.replace("$1", "")
    return 1


def fetch_titles(client, namespace, filename, use_categories=False):
    out = config.RAW / filename
    done = title_set(out, "category" if use_categories else "title")
    params = {
        "action": "query",
        "list": "allcategories" if use_categories else "allpages",
        "aclimit" if use_categories else "aplimit": "max",
        "format": "json",
        "formatversion": 2,
    }
    if not use_categories:
        params["apnamespace"] = namespace
    count = 0
    for data in client.query_all(params, follow=("accontinue" if use_categories else "apcontinue",)):
        key = "allcategories" if use_categories else "allpages"
        for item in data["query"][key]:
            title = item["category"] if use_categories else item["title"]
            if title in done:
                continue
            append_jsonl(out, item)
            done.add(title)
            count += 1
            if config.MAX_PAGES and count >= config.MAX_PAGES:
                return count
    return count


def fetch_wikitext(client):
    out = config.RAW / "wikitext.jsonl"
    done = title_set(out, "title")
    index = read_jsonl(config.RAW / "pages_index.jsonl")
    titles = [p["title"] for p in index]
    id_to_title = {p["pageid"]: p["title"] for p in index}
    count = 0
    for group in batches(titles, config.BATCH_SIZE):
        pending = [t for t in group if t not in done]
        if not pending:
            continue
        data = client.get({
            "action": "query",
            "prop": "revisions",
            "titles": "|".join(pending),
            "rvprop": "ids|timestamp|content",
            "rvslots": "main",
            "format": "json",
            "formatversion": 2,
        }, cache_name="wikitext")
        for page in data.get("query", {}).get("pages", []):
            title = id_to_title.get(page.get("pageid"), page.get("title"))
            if title not in pending:
                continue
            revision = (page.get("revisions") or [{}])[0]
            slot = revision.get("slots", {}).get("main", {})
            append_jsonl(out, {
                "pageid": page.get("pageid"),
                "title": title,
                "api_title": page.get("title"),
                "ns": page.get("ns"),
                "revid": revision.get("revid"),
                "timestamp": revision.get("timestamp"),
                "content": slot.get("content", ""),
                "missing": page.get("missing", False),
            })
            done.add(title)
            count += 1
    return count


def fetch_prop(client, prop, out_name, item_key, extra, follow):
    out = config.RAW / out_name
    done = title_set(out, "pageid")
    pages = read_jsonl(config.RAW / "pages_index.jsonl")
    count = 0
    for group in batches(pages, config.BATCH_SIZE):
        pending = [p for p in group if str(p["pageid"]) not in done]
        if not pending:
            continue
        base = {
            "action": "query",
            "prop": prop,
            "pageids": "|".join(str(p["pageid"]) for p in pending),
            "format": "json",
            "formatversion": 2,
        }
        base.update(extra)
        for data in client.query_all(base, follow=follow):
            for page in data.get("query", {}).get("pages", []):
                if str(page.get("pageid")) in done:
                    continue
                append_jsonl(out, {
                    "pageid": page.get("pageid"),
                    "title": page.get("title"),
                    item_key: page.get(item_key, []),
                })
                done.add(str(page.get("pageid")))
                count += 1
    return count


def fetch_props(client):
    total = 0
    total += fetch_prop(client, "categories", "categories.jsonl", "categories",
                        {"cllimit": "max"}, ("clcontinue",))
    total += fetch_prop(client, "links", "links.jsonl", "links",
                        {"pllimit": "max", "plnamespace": 0}, ("plcontinue",))
    total += fetch_prop(client, "images", "images.jsonl", "images",
                        {"imlimit": "max"}, ("imcontinue",))
    total += fetch_prop(client, "templates", "templates.jsonl", "templates",
                        {"tllimit": "max", "tlnamespace": 10}, ("tlcontinue",))
    out = config.RAW / "redirects.jsonl"
    done = title_set(out, "title")
    for record in read_jsonl(config.RAW / "wikitext.jsonl"):
        title = record.get("title")
        if title in done:
            continue
        match = re.match(r"\s*#\s*REDIRECT\s*\[\[([^\]|#]+)", record.get("content", ""), re.I)
        append_jsonl(out, {
            "pageid": record.get("pageid"),
            "title": title,
            "target": match.group(1).strip() if match else None,
        })
        done.add(title)
        total += 1
    return total


def fetch_html(client):
    out = config.RAW / "html.jsonl"
    done = title_set(out, "pageid")
    pages = read_jsonl(config.RAW / "pages_index.jsonl")
    count = 0
    for page in pages:
        pageid = page["pageid"]
        if str(pageid) in done:
            continue
        try:
            data = client.get({
                "action": "parse",
                "pageid": pageid,
                "prop": "text|sections|displaytitle",
                "format": "json",
                "formatversion": 2,
            }, cache_name="parse")
            parsed = data["parse"]
            record = {
                "pageid": pageid,
                "title": parsed.get("title", page["title"]),
                "displaytitle": parsed.get("displaytitle"),
                "html": parsed.get("text", ""),
                "sections": parsed.get("sections", []),
            }
        except ApiError as exc:
            record = {"pageid": pageid, "title": page["title"], "error": str(exc), "html": "", "sections": []}
        append_jsonl(out, record)
        done.add(str(pageid))
        count += 1
    return count


def image_title_from_url(url):
    path = unquote(urlsplit(url).path)
    match = re.search(r"/images/[^/]+/[^/]+/([^/]+)", path)
    if match:
        return "File:" + match.group(1).replace("_", " ")
    return None


def html_image_titles():
    titles = set()
    for record in read_jsonl(config.RAW / "html.jsonl"):
        for url in re.findall(r"https?://[^\s\"'<>]*nocookie\.net/[^\s\"'<>]+", record.get("html", "")):
            title = image_title_from_url(url)
            if title:
                titles.add(title)
    return titles


def fetch_imageinfo(client):
    out = config.RAW / "imageinfo.jsonl"
    done = title_set(out, "title")
    titles = html_image_titles()
    for record in read_jsonl(config.RAW / "images.jsonl"):
        for item in record.get("images", []):
            titles.add(item["title"] if isinstance(item, dict) else item)
    count = 0
    for group in batches(sorted(titles), config.BATCH_SIZE):
        pending = [t for t in group if t not in done]
        if not pending:
            continue
        data = client.get({
            "action": "query",
            "titles": "|".join(pending),
            "prop": "imageinfo",
            "iiprop": "url|size|mime|mediatype|extmetadata",
            "iiurlwidth": config.THUMB_WIDTH,
            "format": "json",
            "formatversion": 2,
        }, cache_name="imageinfo")
        for page in data.get("query", {}).get("pages", []):
            title = page.get("title")
            if not title:
                continue
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata", {})
            append_jsonl(out, {
                "title": title,
                "pageid": page.get("pageid"),
                "missing": page.get("missing", False),
                "url": info.get("url"),
                "thumburl": info.get("thumburl"),
                "thumbwidth": info.get("thumbwidth"),
                "thumbheight": info.get("thumbheight"),
                "width": info.get("width"),
                "height": info.get("height"),
                "size": info.get("size"),
                "mime": info.get("mime"),
                "mediatype": info.get("mediatype"),
                "descriptionurl": info.get("descriptionurl"),
                "license": meta.get("LicenseShortName", {}).get("value"),
                "license_url": meta.get("LicenseUrl", {}).get("value"),
                "artist": meta.get("Artist", {}).get("value"),
            })
            done.add(title)
            count += 1
    return count


def safe_media_name(title):
    name = title.split(":", 1)[-1]
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "image"
    digest = hashlib.sha1(title.encode("utf-8")).hexdigest()
    stem, dot, ext = name.rpartition(".")
    if not dot or len(ext) > 5:
        stem, ext = name, "bin"
    return f"{digest[:2]}/{digest[:10]}_{stem[:80]}.{ext.lower()}"


def fetch_media(client, workers=None):
    from concurrent.futures import ThreadPoolExecutor, as_completed

    out = config.RAW / "media_manifest.jsonl"
    done = title_set(out, "title")
    total_bytes = sum(r.get("bytes", 0) for r in read_jsonl(out))
    pending = []
    for record in read_jsonl(config.RAW / "imageinfo.jsonl"):
        if record.get("missing") or record.get("title") in done:
            continue
        url = record.get("thumburl") or record.get("url")
        if not url or (record.get("size") and record["size"] > 12 * 1024 * 1024):
            continue
        pending.append((record, url))

    def worker(item):
        record, url = item
        relpath = safe_media_name(record["title"])
        dest = config.MEDIA / relpath
        local_client = Client(delay=0.2, max_retries=2)
        try:
            size = local_client.download(url, dest, max_bytes=12 * 1024 * 1024)
        except ApiError:
            return None
        return {
            "title": record["title"],
            "path": f"media/{relpath}",
            "bytes": size,
            "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
            "mime": record.get("mime"),
            "width": record.get("width"),
            "height": record.get("height"),
            "source_url": record.get("url"),
            "thumb_url": record.get("thumburl"),
            "description_url": record.get("descriptionurl"),
            "license": record.get("license"),
            "license_url": record.get("license_url"),
            "artist": record.get("artist"),
        }

    count = 0
    with ThreadPoolExecutor(max_workers=workers or config.MEDIA_WORKERS) as pool:
        futures = [pool.submit(worker, item) for item in pending]
        for future in as_completed(futures):
            result = future.result()
            if result is None:
                continue
            if total_bytes + result["bytes"] > config.MAX_MEDIA_BYTES:
                continue
            total_bytes += result["bytes"]
            append_jsonl(out, result)
            count += 1
    return count


STEPS = {
    "siteinfo": lambda c: fetch_siteinfo(c),
    "titles": lambda c: fetch_titles(c, 0, "pages_index.jsonl"),
    "categories": lambda c: fetch_titles(c, 14, "categories_index.jsonl", use_categories=True),
    "templates": lambda c: fetch_titles(c, 10, "templates_index.jsonl"),
    "wikitext": lambda c: fetch_wikitext(c),
    "props": lambda c: fetch_props(c),
    "html": lambda c: fetch_html(c),
    "imageinfo": lambda c: fetch_imageinfo(c),
    "media": lambda c: fetch_media(c),
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=f"Fetch {config.WIKI_NAME} into {config.RAW}")
    parser.add_argument("steps", nargs="*", choices=list(STEPS) + ["all"], default=["all"])
    args = parser.parse_args(argv)
    client = Client()
    steps = list(STEPS) if args.steps == ["all"] or not args.steps else args.steps
    for step in steps:
        count = STEPS[step](client)
        print(f"{step}: {count} new records")
    print(f"API cache: {client.cache_hits} hits, {client.cache_misses} misses")
