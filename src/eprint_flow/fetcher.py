from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup, Tag

from .jsonio import read_json, write_json
from .paper_dedupe import (
    build_or_update_dedupe_index,
    dedupe_papers,
    keep_new_papers,
    merge_unique_papers,
    paper_key,
    paper_key_set,
    papers_from_payload,
)
from .paths import (
    ARCHIVED,
    FETCHED_PAPERS,
    FETCH_HISTORY,
    PAPER_DEDUPE_INDEX,
    RAW_PAPERS,
    REVIEW_CANDIDATES,
    SELECTED,
)


EPRINT_DAYS_URL = "https://eprint.iacr.org/days/31"
EPRINT_BASE_URL = "https://eprint.iacr.org"
FETCH_WINDOW_DAYS = 31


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

    return dedupe_papers(papers)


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


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_timestamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse_timestamp(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _paper_id(paper: dict[str, Any]) -> str:
    return str(paper.get("eprint_id", "")).strip()


def _load_fetch_entries(path=FETCH_HISTORY) -> list[dict[str, Any]]:
    payload = read_json(path, default={"fetches": []})
    entries = payload.get("fetches", []) if isinstance(payload, dict) else []
    return [entry for entry in entries if isinstance(entry, dict)]


def last_fetch_at(path=FETCH_HISTORY) -> datetime | None:
    entries = _load_fetch_entries(path)
    timestamps = [_parse_timestamp(entry.get("fetched_at")) for entry in entries]
    timestamps = [timestamp for timestamp in timestamps if timestamp is not None]
    return max(timestamps) if timestamps else None


def _status_paths_for_raw(output_path: Path) -> tuple[Path, Path, Path]:
    if output_path == RAW_PAPERS:
        return REVIEW_CANDIDATES, SELECTED, ARCHIVED
    root = output_path.parent
    return root / "review_candidates.json", root / "selected.json", root / "archived.json"


def _index_path_for(output_path: Path, library_path: Path) -> Path:
    if output_path == RAW_PAPERS and library_path == FETCHED_PAPERS:
        return PAPER_DEDUPE_INDEX
    return output_path.parent / "paper_dedupe_index.json"


def _load_status_papers(paths: tuple[Path, ...]) -> list[dict[str, Any]]:
    papers: list[dict[str, Any]] = []
    for path in paths:
        papers.extend(papers_from_payload(read_json(path, default={"papers": []})))
    return papers


def fetch_recent_papers(
    output_path=RAW_PAPERS,
    library_path=FETCHED_PAPERS,
    history_path=FETCH_HISTORY,
) -> list[dict[str, Any]]:
    output_path = Path(output_path)
    library_path = Path(library_path)
    history_path = Path(history_path)
    session = requests.Session()
    url: str | None = EPRINT_DAYS_URL
    papers_by_id: dict[str, dict[str, Any]] = {}
    visited: set[str] = set()
    fetched_at = _utc_now()
    previous_fetch = last_fetch_at(history_path)
    mode = (
        "incremental"
        if previous_fetch is not None and fetched_at - previous_fetch < timedelta(days=FETCH_WINDOW_DAYS)
        else "refresh"
    )

    while url and url not in visited:
        visited.add(url)
        response = session.get(url, timeout=45)
        response.raise_for_status()
        for paper in parse_days_page(response.text):
            papers_by_id[paper["eprint_id"]] = paper
        url = _next_page_url(response.text, url)

    papers = dedupe_papers(papers_by_id.values())
    if not papers:
        raise RuntimeError("No papers parsed from ePrint /days/31; page structure may have changed.")

    existing_library = papers_from_payload(read_json(library_path, default={"papers": []}))
    existing_raw = papers_from_payload(read_json(output_path, default={"papers": []}))
    seen_before_fetch = paper_key_set(existing_library)
    visible_status_keys = paper_key_set(_load_status_papers(_status_paths_for_raw(output_path)))
    new_papers = [
        paper
        for paper in keep_new_papers(papers, seen_before_fetch)
        if paper_key(paper) not in visible_status_keys
    ]
    merged_library = merge_unique_papers(existing_library, papers)
    pending_raw = merge_unique_papers(existing_raw, new_papers)
    build_or_update_dedupe_index(
        {"all_fetched": merged_library, "raw": pending_raw},
        path=_index_path_for(output_path, library_path),
    )

    updated_dates = sorted(
        str(paper.get("updated", "")).strip()
        for paper in papers
        if str(paper.get("updated", "")).strip()
    )
    fetched_at_text = _iso_timestamp(fetched_at)
    source_payload = {
        "fetched_at": fetched_at_text,
        "source_url": EPRINT_DAYS_URL,
        "pages_fetched": len(visited),
        "updated_start": updated_dates[0] if updated_dates else "",
        "updated_end": updated_dates[-1] if updated_dates else "",
    }
    write_json(
        library_path,
        {
            **source_payload,
            "count": len(merged_library),
            "latest_source_count": len(papers),
            "papers": merged_library,
        },
    )
    payload = {
        **source_payload,
        "mode": mode,
        "previous_fetch_at": _iso_timestamp(previous_fetch) if previous_fetch else "",
        "source_count": len(papers),
        "new_count": len(new_papers),
        "duplicate_count": len(papers) - len(new_papers),
        "count": len(pending_raw),
        "papers": pending_raw,
    }
    write_json(output_path, payload)
    entries = _load_fetch_entries(history_path)
    entries.append(
        {
            **source_payload,
            "mode": mode,
            "source_count": len(papers),
            "new_count": len(new_papers),
            "duplicate_count": len(papers) - len(new_papers),
            "pending_raw_count": len(pending_raw),
            "library_count": len(merged_library),
            "new_paper_ids": [_paper_id(paper) for paper in new_papers],
        }
    )
    write_json(history_path, {"count": len(entries), "fetches": entries})
    return new_papers
