import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_RULES = {
    "character": ["character", "cast", "people", "person"],
    "episode": ["episode", "chapter", "webisode"],
    "ability": ["ability", "abilities", "power", "powers"],
    "location": ["location", "places", "setting"],
    "organization": ["organization", "companies", "groups", "team"],
    "event": ["event", "timeline", "battle"],
    "media": ["books", "comics", "novels", "films", "television", "video games", "media"],
    "person": ["actors", "producers", "writers", "crew", "production"],
    "disambiguation": ["disambiguation"],
}
RULES = dict(DEFAULT_RULES)

WIKI_SLUG = "heroes"
WIKI_NAME = "Heroes Wiki"
SERVER = "https://heroes.fandom.com"
SERVER_NETLOC = "heroes.fandom.com"
API_URL = "https://heroes.fandom.com/api.php"
WIKI_BASE = "https://heroes.fandom.com/wiki/"

DATA = ROOT / "data" / WIKI_SLUG
RAW = DATA / "raw"
MEDIA = DATA / "media"
INDEX = DATA / "index"
EXPORT = DATA / "export"
CACHE = ROOT / ".cache" / WIKI_SLUG / "api"
DB_FILE = f"{WIKI_SLUG}.sqlite3"

USER_AGENT = "Ennu/1.0 (generic Fandom wiki archiver; respectful batch use)"

REQUEST_DELAY = 0.12
DOWNLOAD_DELAY = 0.05
MAX_RETRIES = 5
TIMEOUT = 40
BATCH_SIZE = 50
THUMB_WIDTH = 960
MAX_MEDIA_BYTES = 256 * 1024 * 1024
MEDIA_WORKERS = 8
MAX_PAGES = None

NAMESPACES = {"article": 0, "category": 14, "template": 10, "file": 6}

FIELDS = (
    "pages_index.jsonl",
    "categories_index.jsonl",
    "templates_index.jsonl",
    "wikitext.jsonl",
    "categories.jsonl",
    "links.jsonl",
    "images.jsonl",
    "templates.jsonl",
    "redirects.jsonl",
    "html.jsonl",
    "imageinfo.jsonl",
    "siteinfo.json",
)


def configure(wiki, out=None, name=None, api_url=None, limit=None,
              cache=None, thumb_width=None, workers=None, delay=None, rules=None):
    global WIKI_SLUG, WIKI_NAME, SERVER, SERVER_NETLOC, API_URL, WIKI_BASE
    global DATA, RAW, MEDIA, INDEX, EXPORT, CACHE, DB_FILE
    global THUMB_WIDTH, MEDIA_WORKERS, MAX_PAGES, REQUEST_DELAY, USER_AGENT, RULES

    host = wiki if "." in wiki else f"{wiki}.fandom.com"
    WIKI_SLUG = host.split(".")[0]
    WIKI_NAME = name or WIKI_SLUG.replace("-", " ").replace("_", " ").title()
    SERVER = "https://" + host
    SERVER_NETLOC = host
    API_URL = api_url or SERVER + "/api.php"
    WIKI_BASE = SERVER + "/wiki/"

    DATA = Path(out).resolve() if out else ROOT / "data" / WIKI_SLUG
    RAW = DATA / "raw"
    MEDIA = DATA / "media"
    INDEX = DATA / "index"
    EXPORT = DATA / "export"
    CACHE = Path(cache).resolve() if cache else ROOT / ".cache" / WIKI_SLUG / "api"
    DB_FILE = f"{WIKI_SLUG}.sqlite3"

    THUMB_WIDTH = thumb_width or THUMB_WIDTH
    MEDIA_WORKERS = workers or MEDIA_WORKERS
    MAX_PAGES = limit
    REQUEST_DELAY = delay if delay is not None else REQUEST_DELAY
    USER_AGENT = f"Ennu/1.0 (generic Fandom wiki archiver; wiki={WIKI_SLUG}; respectful batch use)"
    if rules:
        RULES = json.loads(Path(rules).read_text(encoding="utf-8"))
    else:
        RULES = dict(DEFAULT_RULES)
