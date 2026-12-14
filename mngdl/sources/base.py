"""Base classes and shared HTTPS download helpers for manga sources."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

import requests

from ..models import ChapterInfo, MangaInfo, VolumeCover

USER_AGENT = "MangaVolDownloader/1.0"


class SourceError(RuntimeError):
    """Raised when a manga source request fails or is blocked."""


class BaseMangaSource(ABC):
    """Abstract interface implemented by every manga source connector."""

    source_id: str = ""
    display_name: str = ""
    supported_languages: tuple[str, ...] = ()  # Empty tuple means all languages supported

    def __init__(self, session: Optional[requests.Session] = None, timeout: int = 18) -> None:
        self.session = session or requests.Session()
        ua = self.session.headers.get("User-Agent", "")
        if not ua or str(ua).startswith("python-requests"):
            self.session.headers["User-Agent"] = USER_AGENT
        self.timeout = timeout

    def supports_language(self, language: str) -> bool:
        if not self.supported_languages or not language or language == "all":
            return True
        return language in self.supported_languages

    @staticmethod
    def _ensure_https(url: str) -> None:
        parsed = urlparse(url)
        if parsed.scheme != "https":
            raise SourceError(f"Seules les URLs HTTPS sont autorisées: {url}")

    @staticmethod
    def _check_not_blocked(resp: requests.Response) -> None:
        body_head = resp.text[:4000]
        if (
            "Just a moment..." in body_head
            or "cf-turnstile" in body_head
            or "Attention Required! | Cloudflare" in body_head
        ):
            raise SourceError("Source protégée par un challenge anti-bot (non contournable).")

    def _request(
        self,
        method: str,
        url: str,
        params: Optional[dict[str, str]] = None,
        data: Optional[dict[str, str]] = None,
        referer: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> requests.Response:
        self._ensure_https(url)
        req_headers = dict(headers) if headers else {}
        if referer:
            req_headers.setdefault("Referer", referer)
        merged_headers = req_headers or None

        last_exc: Optional[Exception] = None
        for attempt in range(3):
            try:
                if method == "POST":
                    resp = self.session.post(
                        url,
                        params=params,
                        data=data,
                        headers=merged_headers,
                        timeout=self.timeout,
                    )
                else:
                    resp = self.session.get(
                        url,
                        params=params,
                        headers=merged_headers,
                        timeout=self.timeout,
                    )
                if resp.status_code == 429:
                    time.sleep(2.0)
                    continue
                if resp.status_code == 403:
                    self._check_not_blocked(resp)
                resp.raise_for_status()
                self._check_not_blocked(resp)
                return resp
            except SourceError:
                raise
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(0.6 * (attempt + 1))
        raise SourceError(f"Erreur réseau ({self.display_name}): {last_exc}")

    def _get_text(
        self,
        url: str,
        params: Optional[dict[str, str]] = None,
        referer: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> str:
        return self._request("GET", url, params=params, referer=referer, headers=headers).text

    def _post_text(
        self,
        url: str,
        data: Optional[dict[str, str]] = None,
        params: Optional[dict[str, str]] = None,
        referer: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> str:
        return self._request("POST", url, params=params, data=data, referer=referer, headers=headers).text

    def _get_json(
        self,
        url: str,
        params: Optional[dict[str, str]] = None,
        referer: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> Any:
        resp = self._request("GET", url, params=params, referer=referer, headers=headers)
        try:
            return resp.json()
        except ValueError as exc:
            raise SourceError(f"Réponse JSON invalide ({self.display_name}): {exc}") from exc

    @staticmethod
    def _normalize_https_url(base_url: str, raw_url: Optional[str]) -> Optional[str]:
        """Resolve relative or protocol-relative URLs and retain only HTTPS links."""
        u = (raw_url or "").strip()
        if not u:
            return None
        if u.startswith("//"):
            u = "https:" + u
        elif not u.startswith(("http://", "https://")):
            u = urljoin(base_url, u)
        return u if u.startswith("https://") else None

    @classmethod
    def _normalize_https_urls(cls, base_url: str, raw_urls: list[str]) -> list[str]:
        """Normalize and deduplicate an ordered list of image URLs to HTTPS."""
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in raw_urls:
            url = cls._normalize_https_url(base_url, raw)
            if url and url not in seen:
                seen.add(url)
                cleaned.append(url)
        return cleaned

    def download_bytes(
        self,
        url: str,
        referer: Optional[str] = None,
        max_bytes: int = 40 * 1024 * 1024,
    ) -> bytes:
        """Download binary asset safely over HTTPS with optional Referer and size limit."""
        self._ensure_https(url)
        headers = {"Referer": referer} if referer else None
        last_exc: Optional[Exception] = None
        for attempt in range(3):
            try:
                with self.session.get(url, headers=headers, timeout=self.timeout, stream=True) as resp:
                    if resp.status_code == 429:
                        time.sleep(2.0)
                        continue
                    resp.raise_for_status()
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in resp.iter_content(chunk_size=65536):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > max_bytes:
                            raise SourceError("Fichier image dépassant la taille maximale autorisée.")
                        chunks.append(chunk)
                    return b"".join(chunks)
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(0.6 * (attempt + 1))
        raise SourceError(f"Échec du téléchargement ({url}): {last_exc}")

    @abstractmethod
    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        """Search manga matching query."""

    @abstractmethod
    def load_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
    ) -> tuple[MangaInfo, list[ChapterInfo], dict[str, list[VolumeCover]]]:
        """Load full series metadata, chapter list, and volume covers."""

    @abstractmethod
    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        """Return ordered HTTPS image URLs for the given chapter or volume bundle."""
