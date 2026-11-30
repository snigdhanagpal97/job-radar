"""Polite async HTTP: per-host concurrency and spacing, retries that honor 429 Retry-After.

It never spoofs session tokens or tries to get past bot protection. A host that keeps
refusing is reported as a failed source.
"""
import asyncio
import random
import time
from urllib.parse import urlsplit

import httpx

UA = "Mozilla/5.0 (compatible; job-radar/1.0; personal internship alerts)"


class Polite:
    def __init__(self, per_host: int = 2, spacing: float = 0.5, timeout: float = 30.0, one_host: bool = False):
        self.client = httpx.AsyncClient(timeout=timeout, follow_redirects=True,
                                        headers={"User-Agent": UA, "Accept": "application/json, text/html;q=0.8"},
                                        limits=httpx.Limits(max_connections=40))
        self.per_host = per_host
        self.one_host = one_host  # treat every URL as one host: strictly serial, `spacing` apart
        self.spacing = spacing
        self._sems: dict[str, asyncio.Semaphore] = {}
        self._last: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _host(self, url):
        if self.one_host:
            return "_all"
        h = urlsplit(url).netloc
        # Workday tenants share infrastructure per wdN cluster; space them together.
        return h.split(".", 1)[1] if h.endswith("myworkdayjobs.com") else h

    async def request(self, method: str, url: str, tries: int | None = None, **kw) -> httpx.Response:
        tries = tries or (1 if self.one_host else 4)  # Workday: a 429 is final; retrying only extends the block
        host = self._host(url)
        slow = host == "_all" or host.endswith("myworkdayjobs.com") or "eightfold" in host or "careers.microsoft.com" in host
        spacing = self.spacing if host == "_all" else (1.5 if slow else self.spacing)
        sem = self._sems.setdefault(host, asyncio.Semaphore(1 if slow else self.per_host))
        lock = self._locks.setdefault(host, asyncio.Lock())
        last_exc = None
        for attempt in range(tries):
            async with sem:
                async with lock:
                    wait = self._last.get(host, 0) + spacing - time.monotonic()
                    if wait > 0:
                        await asyncio.sleep(wait)
                    self._last[host] = time.monotonic()
                try:
                    r = await self.client.request(method, url, **kw)
                except (httpx.TransportError, httpx.TimeoutException) as e:
                    last_exc = e
                    await asyncio.sleep(2 ** attempt + random.random())
                    continue
            if r.status_code == 429 or r.status_code >= 500:
                ra = r.headers.get("retry-after", "")
                delay = float(ra) if ra.isdigit() else (20 if self.one_host else 3) * 2 ** attempt + random.random() * 2
                if attempt < tries - 1:
                    await asyncio.sleep(min(delay, 60))
                    continue
            return r
        raise last_exc or RuntimeError(f"failed {url}")

    async def get(self, url, **kw):
        return await self.request("GET", url, **kw)

    async def post(self, url, **kw):
        return await self.request("POST", url, **kw)

    async def aclose(self):
        await self.client.aclose()
