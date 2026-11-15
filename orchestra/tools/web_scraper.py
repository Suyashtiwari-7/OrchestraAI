"""Web scraper tool: fetches URLs, strips HTML chrome, and compresses relevant text."""

import logging
import re
from typing import Optional
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

try:
    from rich.console import Console
    console = Console()
except Exception:
    class DummyConsole:
        def print(self, *args, **kwargs):
            pass
    console = DummyConsole()

logger = logging.getLogger("orchestra.tools.web_scraper")

MAX_CONTENT_LENGTH = 15000
REQUEST_TIMEOUT = 15
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 OrchestraAI/1.0"

_BOILERPLATE = (
    "cookie policy", "privacy policy", "terms of service", "terms and conditions",
    "all rights reserved", "subscribe to our newsletter", "sign in to read more",
    "accept all cookies", "manage cookies", "follow us on twitter", "share on facebook",
)
_STOPWORDS = {
    "what", "is", "the", "a", "an", "and", "or", "in", "on", "at", "to", "for",
    "of", "with", "by", "how", "why", "who", "when", "tell", "me", "about", "are",
    "was", "were", "this", "that",
}


def compress_scraped_content(text: str, query: Optional[str] = None, max_chars: int = 2500) -> str:
    if not text:
        return ""
    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    if not paragraphs:
        return ""

    cleaned = [p for p in paragraphs if not (len(p) < 60 and any(b in p.lower() for b in _BOILERPLATE))] or paragraphs
    if not query or not query.strip():
        out, cur = [], 0
        for p in cleaned:
            if cur + len(p) > max_chars and out:
                break
            out.append(p)
            cur += len(p) + 2
        return "\n\n".join(out)

    terms = [w.lower().strip("?,!.:'\"") for w in query.split() if len(w) > 2 and w.lower().strip("?,!.:'\"") not in _STOPWORDS]
    if not terms:
        return "\n\n".join(cleaned[:4])[:max_chars]

    scored = []
    for idx, p in enumerate(cleaned):
        low = p.lower()
        score = sum(low.count(t) * (2.0 if f" {t} " in f" {low} " else 1.0) for t in terms)
        if score > 0:
            scored.append((score, idx))
    if not scored:
        return "\n\n".join(cleaned[:4])[:max_chars]

    scored.sort(key=lambda x: x[0], reverse=True)
    selected, cur = set(), 0
    for _, idx in scored:
        p = cleaned[idx]
        if cur + len(p) > max_chars and selected:
            break
        selected.add(idx)
        cur += len(p) + 2
    return "\n\n".join(cleaned[i] for i in sorted(selected))


def extract_url(text: str) -> Optional[str]:
    match = re.search(r'(https?://[^\s<>"\']+)', text)
    return match.group(1) if match else None


def validate_url(url: str) -> bool:
    try:
        p = urlparse(url)
        return p.scheme in ("http", "https") and bool(p.netloc)
    except Exception:
        return False


def _scrape_error(url: str, msg: str) -> dict:
    return {"success": False, "url": url, "title": "", "content": "", "word_count": 0, "error": msg}


def scrape_url(url: str, query: Optional[str] = None, max_chars: int = MAX_CONTENT_LENGTH) -> dict:
    if not validate_url(url):
        return _scrape_error(url, f"Invalid URL: {url}")
    try:
        console.print(f"  [dim]🌐 Fetching {url}...[/dim]")
        with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
            resp = client.get(url)
            resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")
        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        for el in soup(["script", "style", "nav", "footer", "header", "aside", "form", "iframe", "noscript"]):
            el.decompose()

        cleaned = "\n".join(line.strip() for line in soup.get_text(separator="\n", strip=True).splitlines() if line.strip())
        if query or len(cleaned) > max_chars:
            cleaned = compress_scraped_content(cleaned, query=query, max_chars=max_chars)
        words = len(cleaned.split())
        console.print(f"  [green]✓ Fetched successfully[/green] — [dim]{words} words extracted[/dim]")
        return {"success": True, "url": url, "title": title, "content": cleaned, "word_count": words, "error": None}
    except httpx.TimeoutException:
        return _scrape_error(url, f"Request timed out after {REQUEST_TIMEOUT}s.")
    except httpx.HTTPStatusError as e:
        return _scrape_error(url, f"HTTP {e.response.status_code}: {e.response.reason_phrase}")
    except Exception as e:
        return _scrape_error(url, f"Scraping failed: {e}")


def format_scraped_content(scrape_result: dict) -> str:
    if not scrape_result["success"]:
        return f"Failed to scrape URL: {scrape_result['error']}"
    return (
        f"I scraped the following webpage. Please provide a comprehensive summary.\n\n"
        f"**URL:** {scrape_result['url']}\n**Title:** {scrape_result['title']}\n"
        f"**Word Count:** {scrape_result['word_count']}\n\n---\n\n{scrape_result['content']}"
    )
