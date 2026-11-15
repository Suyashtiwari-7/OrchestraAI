"""Keyless DuckDuckGo HTML/Lite + Wikipedia web search with top-result scraping."""

import logging
import urllib.parse
from typing import List, Dict, Any

import httpx
from bs4 import BeautifulSoup

from .web_scraper import scrape_url

logger = logging.getLogger("orchestra.tools.web_search")

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}


def _unwrap_ddg_redirect(raw_url: str) -> str:
    if "uddg=" in raw_url:
        params = urllib.parse.parse_qs(urllib.parse.urlparse(raw_url).query)
        if "uddg" in params:
            return params["uddg"][0]
    return raw_url


def search_wikipedia(query: str, num_results: int = 3) -> List[Dict[str, str]]:
    try:
        url = f"https://en.wikipedia.org/w/api.php?action=opensearch&search={urllib.parse.quote(query)}&limit={num_results}&namespace=0&format=json"
        res = httpx.get(url, headers=HEADERS, timeout=8.0)
        if res.status_code == 200:
            data = res.json()
            if len(data) >= 4:
                return [{"title": t, "url": u, "snippet": d or f"Wikipedia article about {t}."} for t, d, u in zip(data[1], data[2], data[3])]
    except Exception as e:
        logger.debug(f"Wikipedia fallback search failed: {e}")
    return []


def search_duckduckgo_lite(query: str, num_results: int = 4) -> List[Dict[str, str]]:
    try:
        res = httpx.post("https://lite.duckduckgo.com/lite/", data={"q": query}, headers=HEADERS, timeout=10.0, follow_redirects=True)
        if res.status_code != 200:
            return []
        soup = BeautifulSoup(res.text, "html.parser")
        links, snippets = soup.find_all("a", class_="result-link"), soup.find_all("td", class_="result-snippet")
        results = []
        for idx, link in enumerate(links[:num_results]):
            raw_url, title = link.get("href", ""), link.get_text(strip=True)
            if raw_url and title:
                results.append({"title": title, "url": _unwrap_ddg_redirect(raw_url), "snippet": snippets[idx].get_text(strip=True) if idx < len(snippets) else ""})
        return results
    except Exception as e:
        logger.debug(f"DuckDuckGo Lite search fallback failed: {e}")
    return []


def search_duckduckgo(query: str, num_results: int = 4) -> List[Dict[str, str]]:
    try:
        res = httpx.get(f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}", headers=HEADERS, timeout=15.0, follow_redirects=True)
        if res.status_code == 200:
            soup = BeautifulSoup(res.text, "html.parser")
            results = []
            for elem in soup.find_all("div", class_="result__body")[:num_results]:
                t_el, s_el = elem.find("a", class_="result__url"), elem.find("a", class_="result__snippet")
                if t_el and t_el.get("href"):
                    results.append({"title": t_el.get_text(strip=True), "url": _unwrap_ddg_redirect(t_el["href"]), "snippet": s_el.get_text(strip=True) if s_el else ""})
            if results:
                return results
    except Exception as e:
        logger.debug(f"DuckDuckGo HTML search error: {e}")

    for label, fn in (("DuckDuckGo Lite", search_duckduckgo_lite), ("Wikipedia", search_wikipedia)):
        if hits := fn(query, num_results=num_results):
            logger.info(f"[WebSearch] {label} retrieved {len(hits)} fallback results.")
            return hits
    return []


def execute_web_search(query: str, max_results: int = 4) -> Dict[str, Any]:
    results = search_duckduckgo(query, num_results=max_results)
    if not results:
        return {"success": False, "error": "No search results found or search engines are currently unreachable.", "results": []}

    context = ["SYSTEM DIRECTIVE: Deliver strictly the concise factual answer to the query without conversational filler or extra words."]
    scraped = []
    for i, res in enumerate(results):
        info = f"Source [{i + 1}]: {res['title']} ({res['url']})\nSnippet: {res['snippet']}"
        if i < 2:
            try:
                scrape_res = scrape_url(res["url"], query=query, max_chars=1800)
            except TypeError:
                scrape_res = scrape_url(res["url"])
            if scrape_res.get("success") and scrape_res.get("content"):
                info += f"\nRelevant Content:\n{scrape_res['content'].strip()}\n"
                scraped.append(res)
        context.append(info)

    return {
        "success": True, "query": query, "results": results,
        "context_text": "\n\n=========================================\n".join(context),
        "scraped_sources": scraped,
    }
