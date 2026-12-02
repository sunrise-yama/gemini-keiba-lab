"""キャッシュ＆レート制限付きHTTPフェッチャー。

外部サイトへ過度な負荷をかけないよう、以下の安全設計を徹底する:
1. 取得済みURLはローカル `cache/` に保存し、再取得しない（force_refresh=True時のみ再取得）
2. 実際のリクエスト送信時のみ最小待機間隔（min_interval_sec + ランダムジッター）を制御
3. 適切なUser-Agentとタイムアウトを設定
"""

from __future__ import annotations

import hashlib
import json
import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Callable

import httpx

JST = timezone(timedelta(hours=9))


@dataclass(frozen=True)
class FetchResult:
    """フェッチ結果を表す値オブジェクト。"""

    url: str
    content: str
    from_cache: bool
    status_code: int
    fetched_at: str
    cache_path: Path


class CachedRateLimitedFetcher:
    """ローカルキャッシュ＋リクエスト間隔制御付きHTTPクライアント。"""

    def __init__(
        self,
        cache_dir: Path | str = Path("cache"),
        min_interval_sec: float = 1.5,
        jitter_sec: float = 0.4,
        timeout_sec: float = 15.0,
        user_agent: str = "GeminiKeibaLab/0.2 (+personal-research; read-only)",
        client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval_sec = max(0.0, float(min_interval_sec))
        self.jitter_sec = max(0.0, float(jitter_sec))
        self.timeout_sec = timeout_sec
        self.user_agent = user_agent
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=timeout_sec,
            headers={"User-Agent": user_agent},
            follow_redirects=True,
        )
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn
        self._last_request_ts: float | None = None
        self.network_request_count: int = 0
        self.cache_hit_count: int = 0

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> CachedRateLimitedFetcher:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _cache_paths(self, url: str) -> tuple[Path, Path]:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.html", self.cache_dir / f"{digest}.meta.json"

    def _wait_if_needed(self) -> None:
        if self._last_request_ts is None:
            return
        elapsed = self._clock_fn() - self._last_request_ts
        target = self.min_interval_sec + (random.uniform(0.0, self.jitter_sec) if self.jitter_sec > 0 else 0.0)
        remaining = target - elapsed
        if remaining > 0:
            self._sleep_fn(remaining)

    def fetch(self, url: str, *, force_refresh: bool = False, encoding: str | None = None) -> FetchResult:
        """URLを取得する。キャッシュが存在すればネットワーク通信なしで返却する。"""
        body_path, meta_path = self._cache_paths(url)

        if not force_refresh and body_path.exists() and meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            content = body_path.read_text(encoding="utf-8")
            self.cache_hit_count += 1
            return FetchResult(
                url=url,
                content=content,
                from_cache=True,
                status_code=int(meta.get("status_code", 200)),
                fetched_at=str(meta.get("fetched_at", "")),
                cache_path=body_path,
            )

        self._wait_if_needed()
        response = self._client.get(url)
        self._last_request_ts = self._clock_fn()
        self.network_request_count += 1
        response.raise_for_status()

        if encoding == "auto" or encoding is None:
            try:
                text = response.content.decode("utf-8")
                used_encoding = "utf-8"
            except UnicodeDecodeError:
                text = response.content.decode("euc-jp", errors="replace")
                used_encoding = "euc-jp"
        else:
            text = response.content.decode(encoding, errors="replace")
            used_encoding = encoding
        fetched_at = datetime.now(JST).isoformat(timespec="seconds")

        body_path.write_text(text, encoding="utf-8")
        meta_path.write_text(
            json.dumps(
                {
                    "url": url,
                    "status_code": response.status_code,
                    "fetched_at": fetched_at,
                    "encoding": used_encoding,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        return FetchResult(
            url=url,
            content=text,
            from_cache=False,
            status_code=response.status_code,
            fetched_at=fetched_at,
            cache_path=body_path,
        )
