import re, socket, ipaddress, requests
from urllib.parse import urlparse, urljoin

def _fn(name, description, properties, required):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required}}}

WEB_SEARCH = _fn("web_search", "Search the web (DuckDuckGo). Returns titles, URLs and snippets.",
                 {"query": {"type": "string"}}, ["query"])

FETCH_PAGE = _fn("fetch_page", "Fetch a web page and return its visible text (truncated). Use for the lead's own website.",
                 {"url": {"type": "string"}}, ["url"])

SUBMIT_RESEARCH = _fn(
    "submit_research", "Submit the final research brief. Call this once when research is done.",
    {
        "company_summary": {"type": "string"},
        "recent_signals": {"type": "array", "items": {"type": "string"},
                           "description": "Verified recent news, hires, launches, funding, etc."},
        "likely_needs": {"type": "array", "items": {"type": "string"},
                         "description": "Business needs inferred from evidence"},
        "best_angle": {"type": "string", "description": "Single strongest reason to reach out"},
        "evidence_urls": {"type": "array", "items": {"type": "string"}},
        "fit_score": {"type": "integer", "description": "1 to 10"},
    },
    ["company_summary", "likely_needs", "best_angle", "evidence_urls", "fit_score"])

RESEARCH_TOOLS = [WEB_SEARCH, FETCH_PAGE, SUBMIT_RESEARCH]

WRITE_EMAIL = _fn("write_email", "Return the finished email.",
                  {"subject": {"type": "string"}, "body": {"type": "string"}}, ["subject", "body"])

def web_search(query: str, n: int = 5) -> str:
    try:
        from ddgs import DDGS
        results = DDGS(timeout=10).text(query, max_results=n)
        if not results:
            return "No results."
        return "\n\n".join(f"{r.get('title')}\n{r.get('href')}\n{r.get('body')}" for r in results)
    except Exception as e:
        return f"ERROR searching: {e}"

def _check_public(url):
    """Refuse non-http(s) URLs and anything that resolves to a private/internal address
    (including the AWS metadata service at 169.254.169.254)."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("only http(s) URLs are allowed")
    for info in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80)):
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            raise ValueError("blocked: that address is not on the public internet")

def fetch_page(url: str, limit: int = 6000) -> str:
    try:
        for _ in range(4):                       # follow a few redirects, re-checking each hop
            _check_public(url)
            r = requests.get(url, timeout=15, allow_redirects=False, stream=True,
                             headers={"User-Agent": "Mozilla/5.0 (research-bot)"})
            if r.is_redirect and r.headers.get("Location"):
                url = urljoin(url, r.headers["Location"]); continue
            r.raise_for_status()
            raw = b"".join(c for _, c in zip(range(64), r.iter_content(16384)))   # max ~1 MB
            html = re.sub(r"(?is)<(script|style|noscript).*?>.*?</\1>", " ", raw.decode(r.encoding or "utf-8", "ignore"))
            text = re.sub(r"<[^>]+>", " ", html)
            return re.sub(r"\s+", " ", text).strip()[:limit]
        return "ERROR: too many redirects"
    except Exception as e:
        return f"ERROR fetching {url}: {e}"

def run_client_tool(name: str, args: dict) -> str:
    if name == "web_search":
        return web_search(args["query"])
    if name == "fetch_page":
        return fetch_page(args["url"])
    return f"Unknown tool {name}"
