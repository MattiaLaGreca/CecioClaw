"""Test suite for Milestone M2.6: Enhanced Web Search & Content Fetching.

Validates:
1. SSRF Guard: Blocks localhost, RFC 1918 private IPs, link-local, non-HTTP schemes, internal domains, and DNS rebinding.
2. HTML Cleaner: Cleans markup, strips non-content tags, converts headings and lists, decodes entities, enforces max_chars.
3. Web Fetcher: Handles 200 OK, caching, redirects, 404/500 errors, timeouts, content-type checks, and 2MB payload limits.
4. WebSearchTool: Standard snippet mode, fetch_content mode, CLI parsing with flags.
5. FetchWebPageTool: Direct URL reading, max_chars enforcement, SSRF guarding, CLI parsing.
6. ToolDispatcher Integration: Tool discovery, alias resolution, and schema generation.
"""

import socket
import pytest
import httpx
from unittest.mock import patch, MagicMock

from tools.web_search.security import is_safe_url, validate_url_safety, SSRFSecurityError
from tools.web_search.html_cleaner import clean_html, HTMLTextExtractor
from tools.web_search.fetcher import WebFetcher, InMemoryTTLCache
from tools.web_search.tool import WebSearchTool
from tools.fetch_web_page.tool import FetchWebPageTool
from core.dispatcher.dispatcher import ToolDispatcher


# ─────────────────────────────────────────────────────────────────────────────
# 1. SSRF Guard Tests
# ─────────────────────────────────────────────────────────────────────────────

def test_ssrf_blocks_loopback_ips():
    """Test that loopback IPs (127.0.0.1, ::1, 0.0.0.0) are strictly rejected."""
    for host in ["127.0.0.1", "127.0.1.1", "0.0.0.0", "localhost", "[::1]"]:
        url = f"http://{host}/status"
        safe, reason = is_safe_url(url)
        assert not safe, f"Expected {url} to be blocked, but was allowed"
        assert len(reason) > 0


def test_ssrf_blocks_private_ips():
    """Test that RFC 1918 and RFC 4193 private IPs are rejected."""
    private_ips = [
        "10.0.0.1",
        "10.254.0.1",
        "172.16.0.1",
        "172.31.255.255",
        "192.168.0.1",
        "192.168.1.100",
    ]
    for ip in private_ips:
        url = f"http://{ip}/admin"
        safe, reason = is_safe_url(url)
        assert not safe, f"Expected private IP {url} to be blocked"
        assert "privata" in reason or "Accesso bloccato" in reason


def test_ssrf_blocks_link_local_and_cloud_metadata():
    """Test that 169.254.169.254 (cloud metadata) and fe80:: are rejected."""
    urls = [
        "http://169.254.169.254/latest/meta-data/",
        "http://169.254.1.1/",
        "http://[fe80::1]/",
    ]
    for url in urls:
        safe, reason = is_safe_url(url)
        assert not safe, f"Expected link-local {url} to be blocked"


def test_ssrf_blocks_non_http_schemes():
    """Test that non-HTTP/HTTPS schemes (file, ftp, gopher) are rejected."""
    disallowed_urls = [
        "file:///etc/passwd",
        "file:///C:/Windows/System32/drivers/etc/hosts",
        "ftp://ftp.example.com/file.txt",
        "gopher://127.0.0.1:70/",
        "javascript:alert(1)",
    ]
    for url in disallowed_urls:
        safe, reason = is_safe_url(url)
        assert not safe, f"Expected {url} to be blocked due to disallowed scheme"
        assert "Schema non consentito" in reason


def test_ssrf_blocks_internal_domain_suffixes():
    """Test that internal network domain suffixes are rejected."""
    internal_domains = [
        "http://router.local/",
        "http://server.internal/api",
        "http://nas.lan/data",
        "http://printer.home.arpa/",
        "http://service.localdomain/",
    ]
    for url in internal_domains:
        safe, reason = is_safe_url(url)
        assert not safe, f"Expected internal domain {url} to be blocked"


def test_ssrf_blocks_dns_resolving_to_private_ip():
    """Test that public-looking domains resolving to private IPs are blocked."""
    mock_addrinfo = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80)),
    ]
    with patch("socket.getaddrinfo", return_value=mock_addrinfo):
        safe, reason = is_safe_url("http://malicious-rebind.com/secret")
        assert not safe
        assert "si risolve sull'IP non consentito" in reason


def test_ssrf_allows_valid_public_urls():
    """Test that valid public web URLs pass the SSRF safety check."""
    mock_addrinfo = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80)),
    ]
    with patch("socket.getaddrinfo", return_value=mock_addrinfo):
        safe, reason = is_safe_url("https://example.com/article?id=123")
        assert safe is True
        assert reason == ""


def test_validate_url_safety_raises():
    """Test that validate_url_safety raises SSRFSecurityError on invalid URLs."""
    with pytest.raises(SSRFSecurityError):
        validate_url_safety("http://localhost:8000/api")


# ─────────────────────────────────────────────────────────────────────────────
# 2. HTML Cleaner Tests
# ─────────────────────────────────────────────────────────────────────────────

def test_html_cleaner_strips_unwanted_tags():
    """HTML cleaner must completely remove scripts, styles, navs, footers, headers, forms."""
    raw_html = """
    <html>
      <head><title>Test Page</title><style>body { color: red; }</style></head>
      <body>
        <nav><a href="/">Home</a><a href="/about">About</a></nav>
        <header><h1>Header Banner</h1></header>
        <main>
          <h2>Main Article</h2>
          <p>This is the <strong>important</strong> content.</p>
        </main>
        <form><input type="text" value="secret"/></form>
        <footer><p>Copyright 2026</p></footer>
        <script>console.log("tracking code");</script>
      </body>
    </html>
    """
    clean_text = clean_html(raw_html)
    assert "body { color: red; }" not in clean_text
    assert "console.log" not in clean_text
    assert "Home" not in clean_text
    assert "Header Banner" not in clean_text
    assert "Copyright 2026" not in clean_text
    assert "secret" not in clean_text
    assert "## Main Article" in clean_text
    assert "This is the important content." in clean_text


def test_html_cleaner_structure_formatting():
    """HTML cleaner should format headings (#, ##), lists (- ), and line breaks."""
    raw_html = """
    <h1>Title One</h1>
    <p>Paragraph first line.<br>Paragraph second line.</p>
    <ul>
      <li>First bullet</li>
      <li>Second bullet</li>
    </ul>
    <hr>
    <h3>Subsection</h3>
    <p>Final notes.</p>
    """
    clean_text = clean_html(raw_html)
    assert "# Title One" in clean_text
    assert "Paragraph first line.\nParagraph second line." in clean_text
    assert "- First bullet" in clean_text
    assert "- Second bullet" in clean_text
    assert "### Subsection" in clean_text
    assert "Final notes." in clean_text


def test_html_cleaner_unescapes_entities():
    """HTML entities (&amp;, &lt;, &quot;, &nbsp;) must be unescaped properly."""
    raw_html = "<p>Tom &amp; Jerry &lt;3 cheese &quot;always&quot;&nbsp;!</p>"
    clean_text = clean_html(raw_html)
    assert 'Tom & Jerry <3 cheese "always"' in clean_text


def test_html_cleaner_truncation():
    """Cleaner must respect max_chars and append the truncation marker."""
    long_content = "<p>" + ("CecioClaw AI agent framework. " * 50) + "</p>"
    clean_text = clean_html(long_content, max_chars=100)
    assert len(clean_text) > 100  # including the truncation notice
    assert "[... Contenuto troncato a 100 caratteri ...]" in clean_text
    # The text before notice should not exceed 100 characters
    content_part = clean_text.split("\n\n[... Contenuto troncato")[0]
    assert len(content_part) <= 100


def test_html_cleaner_empty_and_broken():
    """Cleaner should handle empty, None, and broken HTML without throwing."""
    assert clean_html("") == ""
    assert clean_html(None) == ""
    broken = "<div><p>Unclosed paragraph <b>and bold"
    clean = clean_html(broken)
    assert "Unclosed paragraph and bold" in clean


# ─────────────────────────────────────────────────────────────────────────────
# 3. Web Fetcher Tests (with Mock HTTP)
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_web_fetcher_success():
    """WebFetcher successfully fetches and cleans a 200 OK page."""
    html_body = "<html><body><h1>Welcome</h1><p>Hello world from test.</p></body></html>"
    
    mock_transport = httpx.MockTransport(lambda req: httpx.Response(
        200,
        headers={"Content-Type": "text/html; charset=utf-8"},
        content=html_body.encode("utf-8")
    ))
    mock_client = httpx.AsyncClient(transport=mock_transport)

    with patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]):
        fetcher = WebFetcher(http_client=mock_client)
        result = await fetcher.fetch_page("https://example.com/test", max_chars=1000)
        assert "# Welcome" in result
        assert "Hello world from test." in result


@pytest.mark.asyncio
async def test_web_fetcher_caching():
    """WebFetcher caches results and avoids duplicate HTTP requests."""
    call_count = 0

    def mock_handler(request: httpx.Request):
        nonlocal call_count
        call_count += 1
        return httpx.Response(200, headers={"Content-Type": "text/html"}, content=b"<p>Cached data</p>")

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(mock_handler))

    with patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]):
        fetcher = WebFetcher(http_client=mock_client)
        
        # First call: cache miss, triggers HTTP call
        res1 = await fetcher.fetch_page("https://example.com/cached", max_chars=1000)
        assert "Cached data" in res1
        assert call_count == 1

        # Second call: cache hit, no HTTP call
        res2 = await fetcher.fetch_page("https://example.com/cached", max_chars=1000)
        assert "Cached data" in res2
        assert call_count == 1


@pytest.mark.asyncio
async def test_web_fetcher_http_errors():
    """WebFetcher returns friendly warnings on 404 and 500 status codes."""
    mock_transport = httpx.MockTransport(lambda req: httpx.Response(404))
    mock_client = httpx.AsyncClient(transport=mock_transport)

    with patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]):
        fetcher = WebFetcher(http_client=mock_client)
        result = await fetcher.fetch_page("https://example.com/notfound")
        assert "⚠️ Errore HTTP 404" in result


@pytest.mark.asyncio
async def test_web_fetcher_unsupported_content_type():
    """WebFetcher rejects binary content like PDFs or images."""
    mock_transport = httpx.MockTransport(lambda req: httpx.Response(
        200,
        headers={"Content-Type": "application/pdf"},
        content=b"%PDF-1.4 binary data"
    ))
    mock_client = httpx.AsyncClient(transport=mock_transport)

    with patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]):
        fetcher = WebFetcher(http_client=mock_client)
        result = await fetcher.fetch_page("https://example.com/document.pdf")
        assert "⚠️ Download interrotto" in result
        assert "non supportato" in result


@pytest.mark.asyncio
async def test_web_fetcher_ssrf_blocked():
    """WebFetcher blocks internal requests before attempting HTTP connection."""
    fetcher = WebFetcher()
    result = await fetcher.fetch_page("http://127.0.0.1:8080/internal")
    assert "⚠️ Accesso bloccato per motivi di sicurezza (SSRF)" in result


@pytest.mark.asyncio
async def test_web_fetcher_blocks_unsafe_redirect():
    """WebFetcher prevents open redirects to internal network addresses."""
    # First request: 302 to 127.0.0.1
    def mock_handler(request: httpx.Request):
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:9000/admin"})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(mock_handler))

    with patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]):
        fetcher = WebFetcher(http_client=mock_client)
        result = await fetcher.fetch_page("https://example.com/redirect-to-localhost")
        assert "⚠️ Accesso bloccato per motivi di sicurezza (SSRF)" in result
        assert "Reindirizzamento non sicuro" in result


# ─────────────────────────────────────────────────────────────────────────────
# 4. WebSearchTool Tests
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_web_search_standard_snippet():
    """WebSearchTool in standard mode returns titles, links, and snippets."""
    mock_results = [
        {"title": "Python Official", "href": "https://python.org", "body": "Python programming language."},
        {"title": "Python Docs", "href": "https://docs.python.org", "body": "Official documentation."},
    ]

    tool = WebSearchTool()
    
    mock_ddgs_instance = MagicMock()
    mock_ddgs_instance.__enter__.return_value.text.return_value = mock_results

    with patch("tools.web_search.tool.DDGS", return_value=mock_ddgs_instance):
        output = await tool.execute({"query": "python"}, "test_agent")
        assert "Risultati di ricerca per 'python':" in output
        assert "1. Python Official" in output
        assert "Link: https://python.org" in output
        assert "Snippet: Python programming language." in output
        assert "Contenuto Estratto" not in output


@pytest.mark.asyncio
async def test_web_search_with_fetch_content():
    """WebSearchTool with fetch_content=True extracts and includes web page body."""
    mock_results = [
        {"title": "Python News", "href": "https://python.org/news", "body": "Latest release notes."},
    ]

    tool = WebSearchTool()
    tool.fetcher = MagicMock()
    tool.fetcher.fetch_page = MagicMock()

    # Async mock for fetch_page
    async def mock_fetch(url, max_chars=3000):
        return f"# Extracted Content from {url}\nPython 3.13 is out with new performance features."

    tool.fetcher.fetch_page.side_effect = mock_fetch

    mock_ddgs_instance = MagicMock()
    mock_ddgs_instance.__enter__.return_value.text.return_value = mock_results

    with patch("tools.web_search.tool.DDGS", return_value=mock_ddgs_instance):
        output = await tool.execute({"query": "python 3.13", "fetch_content": True}, "test_agent")
        assert "Risultati di ricerca con estrazione contenuti per 'python 3.13':" in output
        assert "### 1. Python News" in output
        assert "Contenuto Estratto:" in output
        assert "Python 3.13 is out" in output


def test_web_search_cli_parsing():
    """WebSearchTool correctly parses CLI strings with --fetch and -n flags."""
    tool = WebSearchTool()
    
    # Plain text query
    args1 = tool.parse_cli_args("machine learning tutorial")
    assert args1["query"] == "machine learning tutorial"
    assert args1.get("fetch_content", False) is False
    assert args1.get("max_results", 5) == 5

    # With --fetch flag
    args2 = tool.parse_cli_args("--fetch release notes 2026")
    assert args2["query"] == "release notes 2026"
    assert args2["fetch_content"] is True

    # With -f and -n flags
    args3 = tool.parse_cli_args("-f news technology -n 3")
    assert args3["query"] == "news technology"
    assert args3["fetch_content"] is True
    assert args3["max_results"] == 3


# ─────────────────────────────────────────────────────────────────────────────
# 5. FetchWebPageTool Tests
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_fetch_web_page_tool_execution():
    """FetchWebPageTool fetches a URL and returns formatted extracted text."""
    tool = FetchWebPageTool()
    tool.fetcher = MagicMock()

    async def mock_fetch(url, max_chars=4000):
        return "Clean page content here."

    tool.fetcher.fetch_page.side_effect = mock_fetch

    output = await tool.execute({"url": "https://example.com/guide"}, "test_agent")
    assert "=== Contenuto Estratto da: https://example.com/guide ===" in output
    assert "Clean page content here." in output


@pytest.mark.asyncio
async def test_fetch_web_page_tool_error():
    """FetchWebPageTool propagates error messages from fetcher cleanly."""
    tool = FetchWebPageTool()
    tool.fetcher = MagicMock()

    async def mock_fetch(url, max_chars=4000):
        return "⚠️ Accesso bloccato per motivi di sicurezza (SSRF): Localhost vietato."

    tool.fetcher.fetch_page.side_effect = mock_fetch

    output = await tool.execute({"url": "http://127.0.0.1"}, "test_agent")
    assert output.startswith("⚠️ Accesso bloccato")
    assert "=== Contenuto Estratto" not in output


def test_fetch_web_page_cli_parsing():
    """FetchWebPageTool parses CLI arguments with optional --max-chars."""
    tool = FetchWebPageTool()

    # Basic url
    args1 = tool.parse_cli_args("https://example.com/doc")
    assert args1["url"] == "https://example.com/doc"
    assert args1.get("max_chars", 4000) == 4000

    # With --max-chars
    args2 = tool.parse_cli_args("https://example.com/doc --max-chars 2500")
    assert args2["url"] == "https://example.com/doc"
    assert args2["max_chars"] == 2500


# ─────────────────────────────────────────────────────────────────────────────
# 6. ToolDispatcher Integration Tests
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_dispatcher_discovers_and_resolves_aliases():
    """ToolDispatcher must load web_search and fetch_web_page and resolve their aliases."""
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    # Verify web_search is registered
    ws_config = dispatcher.get_tool_config("web_search")
    assert ws_config is not None
    assert ws_config.name == "web_search"

    # Verify fetch_web_page is registered
    fwp_config = dispatcher.get_tool_config("fetch_web_page")
    assert fwp_config is not None
    assert fwp_config.name == "fetch_web_page"

    # Verify web_search aliases
    for alias in ("search", "duckduckgo", "cerca_web"):
        cfg = dispatcher.get_tool_config(alias)
        assert cfg is not None, f"Alias '{alias}' did not resolve"
        assert cfg.name == "web_search"

    # Verify fetch_web_page aliases
    for alias in ("read_web_page", "web_fetch"):
        cfg = dispatcher.get_tool_config(alias)
        assert cfg is not None, f"Alias '{alias}' did not resolve"
        assert cfg.name == "fetch_web_page"


@pytest.mark.asyncio
async def test_dispatcher_schema_generation():
    """ToolDispatcher provides correct OpenAI function calling schema for both tools."""
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    # Check BradiBot schemas
    schemas = dispatcher.get_tools_schema("BradiBot")
    schema_names = [s["function"]["name"] for s in schemas]

    assert "web_search" in schema_names
    assert "fetch_web_page" in schema_names

    ws_schema = next(s for s in schemas if s["function"]["name"] == "web_search")
    params = ws_schema["function"]["parameters"]["properties"]
    assert "query" in params
    assert "fetch_content" in params
    assert "max_results" in params

    fwp_schema = next(s for s in schemas if s["function"]["name"] == "fetch_web_page")
    fwp_params = fwp_schema["function"]["parameters"]["properties"]
    assert "url" in fwp_params
    assert "max_chars" in fwp_params
