"""Asynchronous web page fetcher with SSRF guard, size limits, and in-memory TTL/LRU cache."""

import logging
import time
from collections import OrderedDict
from typing import Dict, Any, Optional
import httpx

from .security import is_safe_url, SSRFSecurityError
from .html_cleaner import clean_html

logger = logging.getLogger("cecioclaw.tools.web_search.fetcher")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36 (compatible; CecioClaw/2.6)"
)

DEFAULT_TIMEOUT = httpx.Timeout(15.0, connect=5.0, read=10.0, write=5.0)
MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MB limit
DEFAULT_CACHE_TTL = 900  # 15 minutes
MAX_CACHE_ENTRIES = 128
MAX_REDIRECTS = 5

ALLOWED_CONTENT_TYPES = (
    "text/html",
    "text/plain",
    "application/xhtml+xml",
    "application/json",
    "text/xml",
    "text/markdown",
    "application/xml",
)


class InMemoryTTLCache:
    """Thread-safe / async-friendly LRU cache with TTL expiration."""

    def __init__(self, max_entries: int = MAX_CACHE_ENTRIES, default_ttl: int = DEFAULT_CACHE_TTL):
        self.max_entries = max_entries
        self.default_ttl = default_ttl
        self._cache: OrderedDict[str, Dict[str, Any]] = OrderedDict()

    def get(self, key: str) -> Optional[str]:
        now = time.time()
        if key not in self._cache:
            return None
        entry = self._cache[key]
        if now - entry["timestamp"] > entry["ttl"]:
            # Expired
            del self._cache[key]
            return None
        # Move to end (MRU)
        self._cache.move_to_end(key)
        return entry["content"]

    def set(self, key: str, content: str, ttl: Optional[int] = None) -> None:
        now = time.time()
        ttl_val = ttl if ttl is not None else self.default_ttl

        # Purge expired entries if at capacity
        if len(self._cache) >= self.max_entries:
            expired_keys = [k for k, v in self._cache.items() if now - v["timestamp"] > v["ttl"]]
            for k in expired_keys:
                del self._cache[k]

        # If still at capacity, pop oldest (LRU)
        if len(self._cache) >= self.max_entries:
            self._cache.popitem(last=False)

        self._cache[key] = {
            "content": content,
            "timestamp": now,
            "ttl": ttl_val
        }
        self._cache.move_to_end(key)

    def clear(self) -> None:
        self._cache.clear()

    def __len__(self) -> int:
        return len(self._cache)


class WebFetcher:
    """Asynchronous HTTP web fetcher with SSRF protection, size limits and text extraction."""

    def __init__(
        self,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout: httpx.Timeout = DEFAULT_TIMEOUT,
        max_bytes: int = MAX_RESPONSE_BYTES,
        cache_ttl: int = DEFAULT_CACHE_TTL,
        cache_max_entries: int = MAX_CACHE_ENTRIES,
        http_client: Optional[httpx.AsyncClient] = None
    ):
        self.user_agent = user_agent
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.cache = InMemoryTTLCache(max_entries=cache_max_entries, default_ttl=cache_ttl)
        self._custom_client = http_client

    async def _fetch_url_raw(self, url: str) -> str:
        """Fetch raw HTML/text content from a URL safely, handling redirects with SSRF check."""
        current_url = url
        redirect_count = 0

        headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.5",
            "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
        }

        # Validate initial URL
        is_safe, reason = is_safe_url(current_url)
        if not is_safe:
            raise SSRFSecurityError(reason)

        client_to_use = self._custom_client
        should_close_client = False
        if client_to_use is None:
            client_to_use = httpx.AsyncClient(timeout=self.timeout, follow_redirects=False)
            should_close_client = True

        try:
            while redirect_count <= MAX_REDIRECTS:
                # Stream response to enforce size limit before downloading huge payloads
                async with client_to_use.stream("GET", current_url, headers=headers) as response:
                    # Check for redirect
                    if response.is_redirect:
                        redirect_count += 1
                        if redirect_count > MAX_REDIRECTS:
                            raise httpx.TooManyRedirects(f"Troppi reindirizzamenti (superato limite {MAX_REDIRECTS}).")

                        location = response.headers.get("location")
                        if not location:
                            raise httpx.RequestError("Reindirizzamento senza header Location.")

                        # Resolve relative redirect URLs against current URL
                        next_url = str(response.url.join(location))
                        
                        # Validate next URL against SSRF
                        is_safe, reason = is_safe_url(next_url)
                        if not is_safe:
                            raise SSRFSecurityError(f"Reindirizzamento non sicuro verso '{next_url}': {reason}")

                        current_url = next_url
                        continue

                    # Validate HTTP status code
                    response.raise_for_status()

                    # Validate Content-Type
                    content_type = response.headers.get("content-type", "").lower()
                    mime_type = content_type.split(";")[0].strip() if content_type else "text/html"
                    if mime_type and not any(allowed in mime_type for allowed in ALLOWED_CONTENT_TYPES):
                        raise ValueError(
                            f"Tipo di contenuto non supportato: '{mime_type}'. "
                            "Sono supportati unicamente documenti HTML o testuali."
                        )

                    # Validate Content-Length header if present
                    content_length_header = response.headers.get("content-length")
                    if content_length_header:
                        try:
                            content_length = int(content_length_header)
                            if content_length > self.max_bytes:
                                raise ValueError(
                                    f"Dimensione dichiarata della pagina ({content_length} bytes) "
                                    f"supera il limite massimo consentito ({self.max_bytes} bytes)."
                                )
                        except ValueError as e:
                            if "supera il limite" in str(e):
                                raise

                    # Read streamed chunks with size enforcement
                    body_bytes = bytearray()
                    async for chunk in response.aiter_bytes():
                        body_bytes.extend(chunk)
                        if len(body_bytes) > self.max_bytes:
                            raise ValueError(
                                f"Dimensione della pagina scaricata ha superato il limite di "
                                f"{self.max_bytes // (1024 * 1024)} MB. Download interrotto."
                            )

                    # Decode text using response encoding or utf-8 fallback
                    encoding = response.encoding or "utf-8"
                    try:
                        return body_bytes.decode(encoding, errors="replace")
                    except Exception:
                        return body_bytes.decode("utf-8", errors="replace")

            raise httpx.TooManyRedirects("Numero massimo di reindirizzamenti raggiunto.")

        finally:
            if should_close_client:
                await client_to_use.aclose()

    async def fetch_page(self, url: str, max_chars: int = 4000) -> str:
        """Fetch and extract cleaned text from the given URL with caching.

        Args:
            url: The target web page URL.
            max_chars: Maximum characters of plain text to return.

        Returns:
            Cleaned text extracted from the page, or error message.
        """
        # 1. SSRF Safety check
        is_safe, reason = is_safe_url(url)
        if not is_safe:
            return f"⚠️ Accesso bloccato per motivi di sicurezza (SSRF): {reason}"

        # 2. Check cache
        cache_key = f"{url}::{max_chars}"
        cached_result = self.cache.get(cache_key)
        if cached_result is not None:
            logger.debug(f"Cache hit for URL: {url}")
            return cached_result

        # 3. Fetch web page
        logger.info(f"Fetching web page: {url}")
        try:
            raw_html = await self._fetch_url_raw(url)
            clean_text = clean_html(raw_html, max_chars=max_chars)
            
            if not clean_text:
                clean_text = "(Pagina scaricata con successo, ma nessun testo utile estratto.)"

            # 4. Save to cache
            self.cache.set(cache_key, clean_text)
            return clean_text

        except SSRFSecurityError as e:
            return f"⚠️ Accesso bloccato per motivi di sicurezza (SSRF): {e}"
        except httpx.TimeoutException:
            return f"⚠️ Timeout durante il caricamento di '{url}'. Il server non ha risposto in tempo utile."
        except httpx.HTTPStatusError as e:
            return f"⚠️ Errore HTTP {e.response.status_code} durante il recupero di '{url}'."
        except httpx.RequestError as e:
            return f"⚠️ Errore di rete durante la connessione a '{url}': {e}"
        except ValueError as e:
            return f"⚠️ Download interrotto: {e}"
        except Exception as e:
            logger.error(f"Unexpected error fetching {url}: {e}", exc_info=True)
            return f"⚠️ Impossibile leggere la pagina '{url}': {e}"


# Shared singleton instance
_fetcher_instance: Optional[WebFetcher] = None


def get_web_fetcher() -> WebFetcher:
    """Get or initialize the shared WebFetcher instance."""
    global _fetcher_instance
    if _fetcher_instance is None:
        _fetcher_instance = WebFetcher()
    return _fetcher_instance
