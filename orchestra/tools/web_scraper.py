"""
OrchestraAI — Web Scraper Tool
=================================
Fetches content from URLs, strips HTML to extract clean text,
and feeds it to the router for summarization or analysis.
"""

import re
import logging
from typing import Optional, List, Dict, Any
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

# Reasonable limits
MAX_CONTENT_LENGTH = 15000  # Max characters to extract from a page
REQUEST_TIMEOUT = 15        # Seconds
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 OrchestraAI/1.0"
)


def compress_scraped_content(text: str, query: Optional[str] = None, max_chars: int = 2500) -> str:
    """
    Extractive snippet compression to eliminate token bloat:
    - Filters out navigation boilerplate, cookie disclaimers, and footers.
    - If a search query is provided, ranks paragraphs using term relevance.
    - Keeps top relevant paragraphs in natural document order.
    - Limits payload strictly to max_chars to save LLM tokens and keep context sharp.
    """
    if not text:
        return ""

    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    if not paragraphs:
        return ""

    # Common web boilerplate keywords to strip
    boilerplate_phrases = [
        "cookie policy", "privacy policy", "terms of service", "terms and conditions",
        "all rights reserved", "subscribe to our newsletter", "sign in to read more",
        "accept all cookies", "manage cookies", "follow us on twitter", "share on facebook"
    ]

    cleaned_paragraphs = []
    for p in paragraphs:
        p_lower = p.lower()
        if len(p) < 60 and any(b in p_lower for b in boilerplate_phrases):
            continue
        cleaned_paragraphs.append(p)

    if not cleaned_paragraphs:
        cleaned_paragraphs = paragraphs

    if not query or not query.strip():
        # Preserve opening lead paragraphs up to max_chars
        result = []
        cur_len = 0
        for p in cleaned_paragraphs:
            if cur_len + len(p) > max_chars and result:
                break
            result.append(p)
            cur_len += len(p) + 2
        return "\n\n".join(result)

    # Query-focused extractive relevance ranking
    stopwords = {
        "what", "is", "the", "a", "an", "and", "or", "in", "on", "at", "to", "for",
        "of", "with", "by", "how", "why", "who", "when", "tell", "me", "about", "are",
        "was", "were", "this", "that"
    }
    query_terms = [
        w.lower().strip("?,!.:'\"")
        for w in query.split()
        if w.lower().strip("?,!.:'\"") not in stopwords and len(w) > 2
    ]

    if not query_terms:
        return "\n\n".join(cleaned_paragraphs[:4])[:max_chars]

    scored = []
    for idx, p in enumerate(cleaned_paragraphs):
        p_lower = p.lower()
        score = sum(p_lower.count(term) * (2.0 if f" {term} " in f" {p_lower} " else 1.0) for term in query_terms)
        if score > 0:
            scored.append((score, idx, p))

    if not scored:
        return "\n\n".join(cleaned_paragraphs[:4])[:max_chars]

    # Sort descending by relevance score
    scored.sort(key=lambda x: x[0], reverse=True)
    selected_indices = set()
    current_chars = 0

    for score, idx, p in scored:
        if current_chars + len(p) > max_chars and selected_indices:
            break
        selected_indices.add(idx)
        current_chars += len(p) + 2

    # Return selected paragraphs in original natural order
    selected_paragraphs = [cleaned_paragraphs[i] for i in sorted(selected_indices)]
    return "\n\n".join(selected_paragraphs)


def extract_url(text: str) -> Optional[str]:
    """
    Extract the first URL from a text string.

    Handles inputs like:
        - "https://example.com"
        - "/scrape https://example.com"
        - "Summarize this: https://example.com/article"

    Returns:
        The extracted URL or None.
    """
    pattern = r'(https?://[^\s<>"\']+)'
    match = re.search(pattern, text)
    return match.group(1) if match else None


def validate_url(url: str) -> bool:
    """Check if a URL is valid and uses http/https."""
    try:
        parsed = urlparse(url)
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


def scrape_url(url: str, query: Optional[str] = None, max_chars: int = MAX_CONTENT_LENGTH) -> dict:
    """
    Fetch a URL and extract its text content, with smart query-driven extractive compression.

    Args:
        url: The URL to scrape.
        query: Optional search query to extract top relevant snippets and eliminate bloat.
        max_chars: Maximum characters to return.

    Returns:
        Dict with 'success', 'url', 'title', 'content', 'word_count', and 'error' keys.
    """
    if not validate_url(url):
        return {
            "success": False,
            "url": url,
            "title": "",
            "content": "",
            "word_count": 0,
            "error": f"Invalid URL: {url}",
        }

    try:
        console.print(f"  [dim]🌐 Fetching {url}...[/dim]")

        with httpx.Client(
            timeout=REQUEST_TIMEOUT,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            response = client.get(url)
            response.raise_for_status()

        # Parse HTML
        soup = BeautifulSoup(response.text, "html.parser")

        # Extract title
        title = ""
        if soup.title and soup.title.string:
            title = soup.title.string.strip()

        # Remove unwanted elements
        for element in soup(["script", "style", "nav", "footer", "header",
                            "aside", "form", "iframe", "noscript"]):
            element.decompose()

        # Extract text
        text = soup.get_text(separator="\n", strip=True)

        # Clean up excessive whitespace
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        cleaned_text = "\n".join(lines)

        # Compress extractive content based on relevance to query
        if query or len(cleaned_text) > max_chars:
            cleaned_text = compress_scraped_content(cleaned_text, query=query, max_chars=max_chars)

        word_count = len(cleaned_text.split())

        console.print(
            f"  [green]✓ Fetched successfully[/green] — "
            f"[dim]{word_count} words extracted[/dim]"
        )

        return {
            "success": True,
            "url": url,
            "title": title,
            "content": cleaned_text,
            "word_count": word_count,
            "error": None,
        }

    except httpx.TimeoutException:
        return {
            "success": False,
            "url": url,
            "title": "",
            "content": "",
            "word_count": 0,
            "error": f"Request timed out after {REQUEST_TIMEOUT}s.",
        }
    except httpx.HTTPStatusError as e:
        return {
            "success": False,
            "url": url,
            "title": "",
            "content": "",
            "word_count": 0,
            "error": f"HTTP {e.response.status_code}: {e.response.reason_phrase}",
        }
    except Exception as e:
        return {
            "success": False,
            "url": url,
            "title": "",
            "content": "",
            "word_count": 0,
            "error": f"Scraping failed: {str(e)}",
        }


def format_scraped_content(scrape_result: dict) -> str:
    """
    Format scraped content into a prompt for the LLM to summarize.

    Args:
        scrape_result: The result dict from scrape_url().

    Returns:
        A formatted string to send to the LLM.
    """
    if not scrape_result["success"]:
        return f"Failed to scrape URL: {scrape_result['error']}"

    return (
        f"I scraped the following webpage. Please provide a comprehensive summary.\n\n"
        f"**URL:** {scrape_result['url']}\n"
        f"**Title:** {scrape_result['title']}\n"
        f"**Word Count:** {scrape_result['word_count']}\n\n"
        f"---\n\n"
        f"{scrape_result['content']}"
    )
