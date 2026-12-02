import hashlib
import json
import random
import time
from pathlib import Path
from urllib.parse import urlencode

import requests

from . import config


class ApiError(RuntimeError):
    pass


class Client:
    def __init__(self, cache_dir=None, delay=None, max_retries=None):
        self.cache_dir = Path(cache_dir or config.CACHE)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.delay = config.REQUEST_DELAY if delay is None else delay
        self.max_retries = config.MAX_RETRIES if max_retries is None else max_retries
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": config.USER_AGENT,
            "Accept": "application/json",
        })
        self._last_call = 0.0
        self._last_download = 0.0
        self.cache_hits = 0
        self.cache_misses = 0

    def _throttle(self, kind="api"):
        key = "_last_call" if kind == "api" else "_last_download"
        delay = self.delay if kind == "api" else config.DOWNLOAD_DELAY
        wait = delay - (time.monotonic() - getattr(self, key))
        if wait > 0:
            time.sleep(wait)
        setattr(self, key, time.monotonic())

    def _cache_path(self, name, params):
        payload = json.dumps(params, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        digest = hashlib.sha256((name + "?" + payload).encode("utf-8")).hexdigest()
        return self.cache_dir / f"{name}-{digest}.json"

    def get(self, params, cache_name="api"):
        path = self._cache_path(cache_name, params)
        if path.exists():
            self.cache_hits += 1
            return json.loads(path.read_text(encoding="utf-8"))
        self.cache_misses += 1
        self._throttle()
        last_error = None
        for attempt in range(self.max_retries):
            try:
                response = self.session.get(config.API_URL, params=params, timeout=config.TIMEOUT)
                if response.status_code in (429, 500, 502, 503, 504):
                    last_error = f"HTTP {response.status_code}"
                    time.sleep(min(2 ** attempt, 30) + random.uniform(0, 0.5))
                    continue
                response.raise_for_status()
                data = response.json()
                if "error" in data:
                    raise ApiError(f"{data['error'].get('code')}: {data['error'].get('info')}")
                path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                return data
            except (requests.RequestException, ValueError, ApiError) as exc:
                last_error = str(exc)
                if isinstance(exc, ApiError) and "badvalue" in str(exc).lower():
                    raise
                time.sleep(min(2 ** attempt, 30) + random.uniform(0, 0.5))
        raise ApiError(f"request failed after {self.max_retries} attempts: {last_error}")

    def query_all(self, base, follow=("continue",)):
        params = dict(base)
        while True:
            data = self.get(params)
            yield data
            cont = {}
            for key in follow:
                if key in data.get("continue", {}):
                    cont[key] = data["continue"][key]
            for key, value in data.get("continue", {}).items():
                if key not in follow and key != "continue":
                    cont[key] = value
            if not cont:
                break
            params = dict(base)
            params.update(cont)

    def download(self, url, dest, max_bytes=None):
        dest = Path(dest)
        if dest.exists() and dest.stat().st_size > 0:
            return dest.stat().st_size
        self._throttle("download")
        last_error = None
        for attempt in range(self.max_retries):
            try:
                with self.session.get(url, stream=True, timeout=config.TIMEOUT) as response:
                    if response.status_code in (429, 500, 502, 503, 504):
                        last_error = f"HTTP {response.status_code}"
                        time.sleep(min(2 ** attempt, 30))
                        continue
                    response.raise_for_status()
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    size = 0
                    with dest.open("wb") as handle:
                        for chunk in response.iter_content(chunk_size=64 * 1024):
                            if not chunk:
                                continue
                            size += len(chunk)
                            if max_bytes and size > max_bytes:
                                raise ApiError(f"download exceeds {max_bytes} bytes: {url}")
                            handle.write(chunk)
                    return size
            except (requests.RequestException, ApiError) as exc:
                last_error = str(exc)
                if dest.exists():
                    dest.unlink()
                time.sleep(min(2 ** attempt, 30))
        raise ApiError(f"download failed after {self.max_retries} attempts: {url} ({last_error})")
