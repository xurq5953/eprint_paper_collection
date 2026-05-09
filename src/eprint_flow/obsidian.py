from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

from .config import load_settings
from .jsonio import read_json
from .paths import SELECTED


MATCH_ORDER = ["Strong Match", "Possible Match", "Weak Match"]


def _vault_path() -> Path:
    return Path(load_settings().obsidian_vault)


def _safe_filename(text: str, max_len: int = 120) -> str:
    text = re.sub(r'[<>:"/\\|?*\n\r\t]', " ", text)
    text = re.sub(r"\s+", " ", text).strip().rstrip(".")
    return text[:max_len].strip() or "untitled"


def _yaml_list(values: list[str]) -> str:
    if not values:
        return "[]"
    return "[" + ", ".join('"' + value.replace('"', '\\"') + '"' for value in values) + "]"


def _note_path(vault: Path, paper: dict[str, Any]) -> Path:
    file_name = f"{paper['eprint_id'].replace('/', '-')} - {_safe_filename(paper.get('title', ''))}.md"
    return vault / "论文待阅读" / "papers" / file_name


def _paper_note(paper: dict[str, Any], zotero_key: str = "") -> str:
    tags = paper.get("tags", [])
    authors = paper.get("authors", [])
    return "\n".join(
        [
            "---",
            "status: to-read",
            f'match_level: "{paper.get("match_level", "")}"',
            f"tags: {_yaml_list(tags)}",
            f'eprint_id: "{paper.get("eprint_id", "")}"',
            f'url: "{paper.get("paper_url", "")}"',
            f'pdf_url: "{paper.get("pdf_url", "")}"',
            f'zotero_key: "{zotero_key or paper.get("zotero_key", "")}"',
            f'added_date: "{date.today().isoformat()}"',
            "---",
            "",
            f"# {paper.get('title', '')}",
            "",
            f"Authors: {', '.join(authors)}",
            "",
            f"ePrint: [{paper.get('eprint_id', '')}]({paper.get('paper_url', '')}) | [PDF]({paper.get('pdf_url', '')})",
            "",
            f"Match: **{paper.get('match_level', '')}** ({paper.get('relevance_score', '')}/100)",
            "",
            "## 中文摘要",
            "",
            paper.get("chinese_summary", ""),
            "",
            "## 推荐理由",
            "",
            paper.get("reason", ""),
            "",
            "## 个人笔记",
            "",
            paper.get("note", ""),
            "",
            "## 原始摘要",
            "",
            paper.get("abstract", ""),
            "",
        ]
    )


def update_obsidian(
    selected_path=SELECTED,
    selected_papers: list[dict[str, Any]] | None = None,
    zotero_keys: dict[str, str] | None = None,
) -> list[Path]:
    vault = _vault_path()
    target_dir = vault / "论文待阅读"
    papers_dir = target_dir / "papers"
    papers_dir.mkdir(parents=True, exist_ok=True)

    if selected_papers is None:
        if not Path(selected_path).exists():
            selected_papers = []
        else:
            payload = read_json(selected_path)
            selected_papers = payload["papers"] if isinstance(payload, dict) and "papers" in payload else payload
    zotero_keys = zotero_keys or {}

    written: list[Path] = []
    note_links: list[tuple[str, dict[str, Any], Path]] = []
    for paper in selected_papers:
        note = _note_path(vault, paper)
        paper["zotero_key"] = zotero_keys.get(paper["eprint_id"], paper.get("zotero_key", ""))
        note.write_text(_paper_note(paper, paper.get("zotero_key", "")), encoding="utf-8")
        written.append(note)
        note_links.append((paper.get("match_level", "Weak Match"), paper, note))

    lines = [
        "# ePrint Inbox",
        "",
        f"Last updated: {date.today().isoformat()}",
        "",
        f"Total selected: {len(selected_papers)}",
        "",
    ]
    for level in MATCH_ORDER:
        rows = [(paper, note) for match, paper, note in note_links if match == level]
        if not rows:
            continue
        lines.extend([f"## {level}", ""])
        for paper, note in rows:
            rel = note.relative_to(vault).as_posix()
            zotero = paper.get("zotero_key", "")
            zotero_text = f" | Zotero: `{zotero}`" if zotero else ""
            lines.append(
                f"- [ ] [[{rel[:-3]}|{paper.get('title', '')}]] "
                f"({paper.get('eprint_id', '')}, {paper.get('relevance_score', '')}/100){zotero_text}"
            )
        lines.append("")

    inbox = target_dir / "ePrint Inbox.md"
    inbox.write_text("\n".join(lines), encoding="utf-8")
    written.append(inbox)
    return written
