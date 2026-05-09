from __future__ import annotations

import re
from datetime import date
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup, Tag

from .jsonio import write_json
from .paths import RAW_PAPERS


EPRINT_DAYS_URL = "https://eprint.iacr.org/days/31"
EPRINT_BASE_URL = "https://eprint.iacr.org"


def _clean(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def _paper_id_from_href(href: str) -> str:
    match = re.search(r"/(\d{4}/\d+)(?:\.pdf)?$", href)
    if not match:
        raise ValueError(f"Cannot parse ePrint id from href: {href}")
    return match.group(1)


def _parse_authors(text: str) -> list[str]:
    text = _clean(text)
    if not text:
        return []
    text = text.replace(" and ", ", ")
    return [part.strip() for part in text.split(",") if part.strip()]


def _next_content_block(header: Tag) -> Tag | None:
    sibling = header.find_next_sibling()
    while sibling is not None:
        if isinstance(sibling, Tag) and "ms-3" in sibling.get("class", []):
            return sibling
        sibling = sibling.find_next_sibling()
    return None


def parse_days_page(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    papers: list[dict[str, Any]] = []

    for header in soup.select("div.paperList > div.d-flex.mb-1"):
        id_link = header.find("a", href=re.compile(r"^/\d{4}/\d+$"))
        if id_link is None:
            continue
        eprint_id = _paper_id_from_href(id_link["href"])
        content = _next_content_block(header)
        if content is None:
            continue

        pdf_link = header.find("a", href=re.compile(r"\.pdf$"))
        updated_text = _clean(header.get_text(" "))
        updated_match = re.search(r"Last updated:\s*(\d{4}-\d{2}-\d{2})", updated_text)

        title_node = content.select_one(".papertitle")
        authors_node = content.select_one(".summaryauthors")
        abstract_node = content.select_one(".paper-abstract")
        category_node = content.select_one(".category")

        papers.append(
            {
                "eprint_id": eprint_id,
                "title": _clean(title_node.get_text(" ") if title_node else ""),
                "authors": _parse_authors(authors_node.get_text(" ") if authors_node else ""),
                "updated": updated_match.group(1) if updated_match else "",
                "abstract": _clean(abstract_node.get_text("\n") if abstract_node else ""),
                "paper_url": urljoin(EPRINT_BASE_URL, f"/{eprint_id}"),
                "pdf_url": urljoin(EPRINT_BASE_URL, f"/{eprint_id}.pdf"),
                "category": _clean(category_node.get_text(" ") if category_node else ""),
                "source": EPRINT_DAYS_URL,
            }
        )

    deduped: dict[str, dict[str, Any]] = {}
    for paper in papers:
        deduped[paper["eprint_id"]] = paper
    return list(deduped.values())


def _next_page_url(html: str, current_url: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    next_link = soup.find("a", string=re.compile(r"Next"))
    if not next_link or not next_link.get("href"):
        return None
    url = urljoin(current_url, next_link["href"])
    parsed = urlparse(url)
    if parsed.netloc != "eprint.iacr.org":
        return None
    return url


def fetch_recent_papers(output_path=RAW_PAPERS) -> list[dict[str, Any]]:
    session = requests.Session()
    url: str | None = EPRINT_DAYS_URL
    papers_by_id: dict[str, dict[str, Any]] = {}
    visited: set[str] = set()

    while url and url not in visited:
        visited.add(url)
        response = session.get(url, timeout=45)
        response.raise_for_status()
        for paper in parse_days_page(response.text):
            papers_by_id[paper["eprint_id"]] = paper
        url = _next_page_url(response.text, url)

    papers = list(papers_by_id.values())
    if not papers:
        raise RuntimeError("No papers parsed from ePrint /days/31; page structure may have changed.")
    updated_dates = sorted(
        str(paper.get("updated", "")).strip()
        for paper in papers
        if str(paper.get("updated", "")).strip()
    )
    payload = {
        "fetched_at": date.today().isoformat(),
        "source_url": EPRINT_DAYS_URL,
        "pages_fetched": len(visited),
        "updated_start": updated_dates[0] if updated_dates else "",
        "updated_end": updated_dates[-1] if updated_dates else "",
        "count": len(papers),
        "papers": papers,
    }
    write_json(output_path, payload)
    return papers
