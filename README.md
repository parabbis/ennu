# Ennu — Fandom wiki scraper and sanitizer

Ennu archives a public Fandom wiki through its MediaWiki API and turns it into a
clean, self-contained dataset. It is wiki-agnostic: point it at any
`<name>.fandom.com` wiki and it will fetch the content, strip Fandom's UI markup,
localize images and emit portable HTML, JSON and SQLite.

The rendered site is behind Cloudflare, so Ennu never scrapes `index.php` pages. It
uses `api.php`, which returns both the original wikitext and the fully rendered
parser HTML. Keeping both means the archive is reproducible and editable later
without re-fetching.

## What it does

- Enumerates all articles, redirects, categories and templates in a wiki.
- Fetches raw wikitext, revision metadata, rendered HTML, section lists, category
  links, outgoing links, image usage, redirect targets and image metadata.
- Downloads image thumbnails locally (bounded concurrency, size caps, SHA-256
  manifest) so the output does not depend on `static.wikia.nocookie.net`.
- Sanitizes the rendered HTML: removes scripts, styles, tracking attributes, ad and
  social widgets, edit links, parser reports and Fandom-only classes; promotes
  lazy-loaded images; rewrites internal links to `/wiki/<title>`; maps Portable
  Infobox classes to a small semantic CSS vocabulary.
- Produces a queryable `SQLite` database with FTS5 full-text search, plus title,
  category and link-graph indices.
- Optionally renders a static, clean HTML preview for visual QA.
- Caches every API response, retries transient failures with backoff, rate-limits
  requests and resumes interrupted runs from JSONL checkpoints.

## Install

Python 3.10+:

```bash
pip install -r requirements.txt
```

## Quick start

```bash
# Archive a wiki completely (this can take a while on large wikis)
python3 -m ennu --wiki pokemon all

# Or run stages separately
python3 -m ennu --wiki pokemon fetch all
python3 -m ennu --wiki pokemon normalize
python3 -m ennu --wiki pokemon export
python3 -m ennu --wiki pokemon check

# Small smoke test: only the first 5 pages, no full media pass
python3 -m ennu --wiki heroes --limit 5 --out ./data/smoke fetch siteinfo titles wikitext html
python3 -m ennu --wiki heroes --out ./data/smoke normalize
```

The `--wiki` value can be a Fandom subdomain (`pokemon`) or a full host
(`pokemon.fandom.com`). Output defaults to `./data/<wiki>` relative to the current
working directory; the API cache lives in `./.cache/<wiki>/api`.

## Options

| flag | meaning |
| --- | --- |
| `--wiki` | Fandom subdomain or host (default: `heroes`) |
| `--name` | Display name used in manifests and the preview |
| `--api-url` | Override the full `api.php` URL |
| `--out` | Output directory |
| `--cache` | API cache directory |
| `--limit` | Maximum number of articles to collect |
| `--thumb-width` | Thumbnail width requested from the image API (default 960) |
| `--workers` | Concurrent media downloads (default 8) |
| `--delay` | Seconds between API calls (default 0.12) |
| `--rules` | JSON file mapping page kinds to category keywords |

### Custom classification rules

Page `kind` detection is heuristic: infobox templates first, then category
keywords. The defaults are generic, but every wiki has its own vocabulary. Supply
your own mapping with `--rules rules.json`:

```json
{
  "character": ["characters", "cast", "heroes"],
  "episode": ["episodes", "chapters"],
  "ability": ["powers", "skills"],
  "location": ["locations", "places"],
  "organization": ["organizations", "groups"]
}
```

## Pipeline

```
api.php ──> data/raw/*.jsonl ──> normalize ──> data/pages.jsonl
              │                                ├── data/index/*.json
              │                                ├── data/<wiki>.sqlite3 (+FTS5)
              └── media manifest ──> data/media/**
                                      └── data/export/preview/*.html
```

Fetch stages: `siteinfo`, `titles`, `categories`, `templates`, `wikitext`, `props`,
`html`, `imageinfo`, `media`. Every stage appends to its JSONL file and skips work
already recorded, so re-running after an interruption is cheap.

## Output

| path | contents |
| --- | --- |
| `data/raw/` | unmodified API responses and the media manifest (provenance) |
| `data/media/` | local thumbnails, named by source-title hash |
| `data/pages.jsonl` | one normalized page per line, sorted by title |
| `data/index/titles.json` | slug/title lookup with page ids and redirect targets |
| `data/index/categories.json` | category name → page ids |
| `data/index/graph.json` | page id → outgoing/incoming links |
| `data/<wiki>.sqlite3` | `pages`, `sections`, `categories`, `links`, `media`, `search` (FTS5) |
| `data/export/preview/` | static clean HTML rendering for QA |

Each page carries `body_html` (sanitized fragment), `sections` (heading + fragment
pairs), `plain_text`, `wikitext` (lightly cleaned source), parsed `infobox`,
`categories`, resolved `links`, `images`, `summary`, redirect target and a per-page
cleaning report.

## Sanitization rules

Removed: `script`, `style`, `noscript`, `iframe`, `object`, `embed`, `form`, `svg`,
`math`, edit sections, navigation chrome, ad/social/tracking classes, comment blocks
(including MediaWiki's "NewPP limit report"), and all attributes except a small
allow-list. `data-*` and `srcset` never reach the output.

Rewritten: lazy images (`data-src` → `src`, `loading="lazy"`), image URLs to
`/media/<path>` when a local copy exists, internal links to `/wiki/<title>`,
external links to `rel="external nofollow"`. Portable Infobox classes become
`.infobox`, `.infobox__title`, `.infobox__row`, `.infobox__label`, `.infobox__value`,
etc. Images that cannot be localized (Fandom global logos and central assets) are
dropped, so no Fandom host is referenced by served HTML.

## Limitations

- Image licensing is wiki-specific. Many Fandom images are non-free and carry no
  license metadata; the manifest records what the API provides, but publication
  decisions are the operator's responsibility.
- Infobox field aliases are generic but not exhaustive; the raw field values are
  always preserved under `infobox.fields`.
- Page parsing is serial and polite; a wiki with hundreds of thousands of pages
  needs a longer run or a smaller `--limit` scope.
- Non-Fandom MediaWiki sites work if they expose the same `api.php` and `/wiki/`
  article path (`--api-url`); siteinfo overrides the detected server at runtime.

## Repository

This directory is a standalone git repository containing the Ennu tool. The parent
project is the Heroes Wiki migration kit, which was produced with an earlier,
wiki-specific version of this scraper.
