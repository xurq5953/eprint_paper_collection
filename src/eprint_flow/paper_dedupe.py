from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .jsonio import read_json, write_json
from .paths import PAPER_DEDUPE_INDEX


STATUS_PRIORITY = ("selected", "review_candidates", "archived", "raw")


def papers_from_payload(payload: object) -> list[dict[str, Any]]:
    papers = payload["papers"] if isinstance(payload, dict) and "papers" in payload else payload
    if not isinstance(papers, list):
        return []
    return [paper for paper in papers if isinstance(paper, dict)]


def paper_id(paper: dict[str, Any]) -> str:
    return re.sub(r"\s+", "", str(paper.get("eprint_id", "") or "")).strip()


def content_hash(paper: dict[str, Any]) -> str:
    parts = [
        _norm(paper.get("title", "")),
        _norm_authors(paper.get("authors", [])),
        _norm(paper.get("updated", "")),
        _norm(paper.get("paper_url", "")),
        _norm(paper.get("pdf_url", "")),
        _norm(paper.get("source", "")),
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def paper_key(paper: dict[str, Any]) -> str:
    eprint_id = paper_id(paper)
    if eprint_id:
        return f"id:{eprint_id}"
    return f"hash:{content_hash(paper)}"


def paper_key_set(papers: Iterable[dict[str, Any]]) -> set[str]:
    return {paper_key(paper) for paper in papers if isinstance(paper, dict)}


def dedupe_papers(papers: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    for paper in papers:
        if not isinstance(paper, dict):
            continue
        by_key[paper_key(paper)] = paper
    return list(by_key.values())


def merge_unique_papers(
    existing: Iterable[dict[str, Any]],
    updates: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    return dedupe_papers([*existing, *updates])


def remove_paper_keys(
    papers: Iterable[dict[str, Any]],
    keys_to_remove: set[str],
) -> list[dict[str, Any]]:
    return [paper for paper in dedupe_papers(papers) if paper_key(paper) not in keys_to_remove]


def keep_new_papers(
    papers: Iterable[dict[str, Any]],
    seen_keys: set[str],
) -> list[dict[str, Any]]:
    return [paper for paper in dedupe_papers(papers) if paper_key(paper) not in seen_keys]


def reconcile_status_lists(
    status_papers: dict[str, Iterable[dict[str, Any]]],
    priority: tuple[str, ...] = STATUS_PRIORITY,
) -> dict[str, list[dict[str, Any]]]:
    assigned: set[str] = set()
    reconciled: dict[str, list[dict[str, Any]]] = {}

    for status in priority:
        kept: list[dict[str, Any]] = []
        for paper in dedupe_papers(status_papers.get(status, [])):
            key = paper_key(paper)
            if key in assigned:
                continue
            assigned.add(key)
            kept.append(paper)
        reconciled[status] = kept

    for status, papers in status_papers.items():
        if status not in reconciled:
            reconciled[status] = dedupe_papers(papers)
    return reconciled


def build_or_update_dedupe_index(
    collections: dict[str, Iterable[dict[str, Any]]],
    path: Path = PAPER_DEDUPE_INDEX,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    existing_payload = read_json(path, default={})
    existing_items = existing_payload.get("papers", {}) if isinstance(existing_payload, dict) else {}
    if not isinstance(existing_items, dict):
        existing_items = {}

    indexed: dict[str, dict[str, Any]] = dict(existing_items)
    for status, papers in collections.items():
        for paper in dedupe_papers(papers):
            key = paper_key(paper)
            previous = indexed.get(key, {}) if isinstance(indexed.get(key), dict) else {}
            first_seen_at = str(previous.get("first_seen_at", "") or now)
            statuses = set(previous.get("statuses", []) if isinstance(previous.get("statuses"), list) else [])
            statuses.add(status)
            indexed[key] = {
                "eprint_id": paper_id(paper),
                "content_hash": content_hash(paper),
                "title": str(paper.get("title", "") or ""),
                "updated": str(paper.get("updated", "") or ""),
                "statuses": sorted(statuses),
                "first_seen_at": first_seen_at,
                "last_seen_at": now,
            }

    payload = {
        "updated_at": now,
        "count": len(indexed),
        "papers": indexed,
    }
    write_json(path, payload)
    return payload


def _norm(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def _norm_authors(value: object) -> str:
    if isinstance(value, list):
        authors = [_norm(item) for item in value]
    else:
        authors = [_norm(part) for part in str(value or "").split(",")]
    return "|".join(author for author in authors if author)
