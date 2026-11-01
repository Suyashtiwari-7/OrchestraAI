"""
OrchestraAI — DuckDuckGo Web Search Tool
=========================================
Keyless, free web search tool using DuckDuckGo HTML endpoint and BeautifulSoup
to gather real-time page content for LLM grounding.
"""

import logging
import httpx
import urllib.parse
from bs4 import BeautifulSoup
from typing import List, Dict, Any, Optional

from .web_scraper import scrape_url, compress_scraped_content

logger = logging.getLogger("orchestra.tools.web_search")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}

def search_wikipedia(query: str, num_results: int = 3) -> List[Dict[str, str]]:
    """
    Fallback search engine using Wikipedia OpenSearch API.
    Zero-key, 100% reliable for encyclopedic, technical, biographical, and factual knowledge.
    """
    try:
        encoded = urllib.parse.quote(query)
        url = f"https://en.wikipedia.org/w/api.php?action=opensearch&search={encoded}&limit={num_results}&namespace=0&format=json"
        res = httpx.get(url, headers=HEADERS, timeout=8.0)
        if res.status_code == 200:
            data = res.json()
            # data is [query, [titles], [descriptions], [urls]]
            if len(data) >= 4:
                titles = data[1]
                descriptions = data[2]
                urls = data[3]
                results = []
                for t, d, u in zip(titles, descriptions, urls):
                    results.append({
                        "title": t,
                        "url": u,
                        "snippet": d if d else f"Wikipedia article about {t}."
                    })
                return results
    except Exception as e:
        logger.debug(f"Wikipedia fallback search failed: {e}")
    return []

def search_duckduckgo_lite(query: str, num_results: int = 4) -> List[Dict[str, str]]:
    """
    Secondary fallback search using DuckDuckGo Lite endpoint.
    Designed for low-bandwidth terminals, bypasses rich HTML bot challenges.
    """
    try:
        url = "https://lite.duckduckgo.com/lite/"
        res = httpx.post(url, data={"q": query}, headers=HEADERS, timeout=10.0, follow_redirects=True)
        if res.status_code != 200:
            return []

        soup = BeautifulSoup(res.text, "html.parser")
        results = []
        links = soup.find_all("a", class_="result-link")
        snippets = soup.find_all("td", class_="result-snippet")

        for idx, link in enumerate(links[:num_results]):
            raw_url = link.get("href", "")
            title = link.get_text(strip=True)
            snippet = snippets[idx].get_text(strip=True) if idx < len(snippets) else ""
            if raw_url and title:
                # Clean redirect if present
                if "uddg=" in raw_url:
                    query_params = urllib.parse.parse_qs(urllib.parse.urlparse(raw_url).query)
                    if "uddg" in query_params:
                        raw_url = query_params["uddg"][0]
                results.append({
                    "title": title,
                    "url": raw_url,
                    "snippet": snippet
                })
        return results
    except Exception as e:
        logger.debug(f"DuckDuckGo Lite search fallback failed: {e}")
    return []

def search_duckduckgo(query: str, num_results: int = 4) -> List[Dict[str, str]]:
    """
    Perform a search on DuckDuckGo HTML endpoint, with graceful fallback to Lite and Wikipedia.
    
    Returns a list of dicts: [{'title': ..., 'url': ..., 'snippet': ...}]
    """
    encoded_query = urllib.parse.quote(query)
    url = f"https://html.duckduckgo.com/html/?q={encoded_query}"
    
    try:
        response = httpx.get(url, headers=HEADERS, timeout=15.0, follow_redirects=True)
        if response.status_code == 200:
            soup = BeautifulSoup(response.text, "html.parser")
            results = []
            
            # Parse search results
            result_elements = soup.find_all("div", class_="result__body")
            for elem in result_elements[:num_results]:
                title_elem = elem.find("a", class_="result__url")
                snippet_elem = elem.find("a", class_="result__snippet")
                
                if title_elem and title_elem.get("href"):
                    raw_url = title_elem.get("href")
                    # Parse redirect url if it starts with //duckduckgo.com/l/?uddg=
                    parsed_url = raw_url
                    if "uddg=" in raw_url:
                        query_params = urllib.parse.parse_qs(urllib.parse.urlparse(raw_url).query)
                        if "uddg" in query_params:
                            parsed_url = query_params["uddg"][0]
                    
                    results.append({
                        "title": title_elem.get_text(strip=True),
                        "url": parsed_url,
                        "snippet": snippet_elem.get_text(strip=True) if snippet_elem else ""
                    })
            
            if results:
                return results
    except Exception as e:
        logger.debug(f"DuckDuckGo HTML search error: {e}")

    # Fallback Engine 1: DuckDuckGo Lite
    lite_results = search_duckduckgo_lite(query, num_results=num_results)
    if lite_results:
        logger.info(f"[WebSearch] DuckDuckGo Lite retrieved {len(lite_results)} fallback results.")
        return lite_results

    # Fallback Engine 2: Wikipedia OpenSearch
    wiki_results = search_wikipedia(query, num_results=num_results)
    if wiki_results:
        logger.info(f"[WebSearch] Wikipedia retrieved {len(wiki_results)} fallback results.")
        return wiki_results

    return []

def execute_web_search(query: str) -> Dict[str, Any]:
    """
    Searches web with dual-engine fallback, extracts query-relevant content snippets,
    and formats concise context without token bloat or fluff.
    """
    search_results = search_duckduckgo(query, num_results=4)
    if not search_results:
        return {
            "success": False,
            "error": "No search results found or search engines are currently unreachable.",
            "results": []
        }
        
    compiled_context = [
        "SYSTEM DIRECTIVE: Deliver strictly the concise factual answer to the query without conversational filler or extra words."
    ]
    scraped_sources = []
    
    # Scrape the top 2 pages with query-targeted extractive compression
    pages_to_scrape = search_results[:2]
    for i, res in enumerate(search_results):
        source_info = f"Source [{i+1}]: {res['title']} ({res['url']})\nSnippet: {res['snippet']}"
        
        if res in pages_to_scrape:
            try:
                scrape_res = scrape_url(res["url"], query=query, max_chars=1800)
            except TypeError:
                scrape_res = scrape_url(res["url"])

            if scrape_res.get("success") and scrape_res.get("content"):
                text_content = scrape_res["content"].strip()
                source_info += f"\nRelevant Content:\n{text_content}\n"
                scraped_sources.append(res)
            
        compiled_context.append(source_info)
        
    full_context_text = "\n\n=========================================\n".join(compiled_context)
    
    return {
        "success": True,
        "query": query,
        "results": search_results,
        "context_text": full_context_text,
        "scraped_sources": scraped_sources
    }
