from __future__ import annotations

import argparse
import html
import sys
import threading
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eprint_flow.ai_ranker import (
    build_ai_ranking_prompt,
    generate_prefilter_keywords,
    level_counts as ai_level_counts,
    load_prefilter_keywords,
    normalize_prefilter_keywords,
    rank_papers_with_ai,
    save_prefilter_keywords,
)
from eprint_flow.config import (
    AI_MODEL_OPTIONS,
    AppSettings,
    DEFAULT_AI_MODEL,
    DEFAULT_AI_TIMEOUT_SECONDS,
    load_settings,
    mask_secret,
    save_settings,
)
from eprint_flow.fetcher import fetch_recent_papers
from eprint_flow.jsonio import read_json, write_json
from eprint_flow.obsidian import update_obsidian
from eprint_flow.paper_dedupe import (
    dedupe_papers,
    merge_unique_papers,
    paper_key,
    paper_key_set,
    papers_from_payload,
    reconcile_status_lists,
    remove_paper_keys,
)
from eprint_flow.paths import (
    AI_PROMPT,
    ARCHIVED,
    DEFAULT_INTEREST_DIRECTION,
    FETCHED_PAPERS,
    FETCH_HISTORY,
    INTEREST_DIRECTION,
    RAW_PAPERS,
    REVIEW_CANDIDATES,
    REVIEW_STATE,
    SELECTED,
)
from eprint_flow.zotero import import_to_zotero


TAG_TRANSLATIONS = {
    "格密码": "Lattice",
    "同态加密": "Homomorphic Encryption",
    "侧信道": "Side Channel",
    "常数时间实现": "Constant-Time",
    "掩码实现": "Masking",
    "多项式环": "Polynomial Ring",
    "后量子候选": "PQC-adjacent",
    "哈希签名/证明": "Hash-Based Signature",
    "隐私计算": "Privacy",
    "安全计算": "Secure Computation",
    "密码工程": "Implementation",
    "实现验证": "Implementation Verification",
    "攻击分析": "Attack Analysis",
    "证明系统": "Proof System",
    "签名": "Signature",
    "密码学": "Cryptography",
    "协议": "Protocol",
    "承诺": "Commitment",
    "区块链": "Blockchain",
    "随机性": "Randomness",
    "哈希": "Hash",
    "椭圆曲线": "Elliptic Curve",
    "待人工判断": "Manual Review",
}


def _args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--candidates", default=str(REVIEW_CANDIDATES))
    parser.add_argument("--selected", default=str(SELECTED))
    parser.add_argument("--archived", default=str(ARCHIVED))
    parser.add_argument("--state", default=str(REVIEW_STATE))
    args, _ = parser.parse_known_args()
    return args


def _papers_from_payload(payload: object) -> list[dict]:
    return papers_from_payload(payload)


def _load_papers(path: Path) -> list[dict]:
    return _papers_from_payload(read_json(path, default={"papers": []}))


def _write_papers(path: Path, papers: list[dict]) -> None:
    papers = dedupe_papers(papers)
    write_json(path, {"count": len(papers), "papers": papers})


def _load_candidates(path: Path) -> list[dict]:
    papers = _load_papers(path)
    for paper in papers:
        paper.setdefault("selected", False)
        paper.setdefault("note", "")
        paper["tags"] = _english_tags(paper.get("tags", []))
        paper["paper_direction"] = _paper_direction(paper)
        paper["chinese_summary"] = _short_summary(paper.get("chinese_summary", ""))
        paper["tags_text"] = ", ".join(paper.get("tags", []))
    return papers


def _paper_count(path: Path) -> int:
    if not path.exists():
        return 0
    return len(_load_papers(path))


def _raw_paper_date_range(path: Path) -> str:
    if not path.exists():
        return ""
    papers = _load_papers(path)
    dates = sorted(
        str(paper.get("updated", "")).strip()
        for paper in papers
        if isinstance(paper, dict) and str(paper.get("updated", "")).strip()
    )
    if not dates:
        return ""
    if dates[0] == dates[-1]:
        return dates[0]
    return f"{dates[0]} - {dates[-1]}"


def _latest_fetch_summary(path: Path = FETCH_HISTORY) -> str:
    if not path.exists():
        return ""
    payload = read_json(path, default={"fetches": []})
    entries = payload.get("fetches", []) if isinstance(payload, dict) else []
    entries = [entry for entry in entries if isinstance(entry, dict)]
    if not entries:
        return ""
    latest = entries[-1]
    fetched_at = str(latest.get("fetched_at", "") or "")
    mode = str(latest.get("mode", "") or "")
    source_count = int(latest.get("source_count", 0) or 0)
    new_count = int(latest.get("new_count", 0) or 0)
    duplicate_count = int(latest.get("duplicate_count", 0) or 0)
    return (
        f"Last fetch: {fetched_at}"
        f" · {mode}"
        f" · source {source_count}"
        f" · new {new_count}"
        f" · seen {duplicate_count}"
    )


def _clear_raw_papers(path: Path = RAW_PAPERS) -> None:
    payload = read_json(path, default={})
    if not isinstance(payload, dict):
        payload = {}
    write_json(
        path,
        {
            **{key: value for key, value in payload.items() if key != "papers"},
            "screened_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "count": 0,
            "papers": [],
        },
    )


def _clear_loaded_candidates() -> None:
    prefixes = ("selected_", "level_", "score_", "tags_", "note_")
    for key in list(st.session_state):
        if key in {"papers", "editor", "archive_preview_ids"} or key.startswith(prefixes):
            st.session_state.pop(key, None)


def _load_interest_direction() -> str:
    if INTEREST_DIRECTION.exists():
        text = INTEREST_DIRECTION.read_text(encoding="utf-8").strip()
        if text:
            return text
    return DEFAULT_INTEREST_DIRECTION


def _load_prompt_preview(interest_direction: str) -> str:
    if AI_PROMPT.exists():
        text = AI_PROMPT.read_text(encoding="utf-8").strip()
        if text:
            return text
    return build_ai_ranking_prompt(interest_direction=interest_direction)


def _normalize_row(row: dict) -> dict:
    item = dict(row)
    tags_text = str(item.pop("tags_text", "") or "")
    item["tags"] = _english_tags([tag.strip() for tag in tags_text.split(",") if tag.strip()])
    item["selected"] = bool(item.get("selected", False))
    item["note"] = "" if pd.isna(item.get("note", "")) else str(item.get("note", ""))
    return item


def _eprint_id(paper: dict) -> str:
    return str(paper.get("eprint_id", "")).strip()


def _merge_unique_by_eprint_id(existing: list[dict], updates: list[dict]) -> list[dict]:
    return merge_unique_papers(existing, updates)


def _sibling_data_path(path: Path, filename: str) -> Path:
    return path.parent / filename


def _write_if_present(path: Path, papers: list[dict]) -> None:
    if path.exists() or papers:
        _write_papers(path, papers)


def _save_review_rows(
    rows: list[dict],
    candidates_path: Path,
    selected_path: Path,
    state_path: Path,
    archived_path: Path | None = None,
    raw_path: Path | None = None,
) -> tuple[int, int]:
    archived_path = archived_path or _sibling_data_path(selected_path, "archived.json")
    raw_path = raw_path or _sibling_data_path(selected_path, "papers_raw.json")
    normalized = dedupe_papers([_normalize_row(row) for row in rows])
    selected = [row for row in normalized if row.get("selected")]
    remaining = [row for row in normalized if not row.get("selected")]
    merged_selected = _merge_unique_by_eprint_id(_load_papers(selected_path), selected)
    selected_keys = paper_key_set(merged_selected)
    remaining = [paper for paper in remaining if paper_key(paper) not in selected_keys]
    candidate_keys = paper_key_set(remaining)
    occupied_keys = selected_keys | candidate_keys
    _write_papers(candidates_path, remaining)
    _write_papers(state_path, remaining)
    _write_papers(selected_path, merged_selected)
    _write_if_present(archived_path, remove_paper_keys(_load_papers(archived_path), occupied_keys))
    _write_if_present(raw_path, remove_paper_keys(_load_papers(raw_path), occupied_keys))
    return len(merged_selected), len(remaining)


def _archive_preview_ids(visible_rows: list[dict], target_id: str) -> list[str]:
    visible_ids = [_eprint_id(row) for row in visible_rows]
    if not target_id or target_id not in visible_ids:
        return []
    eligible_ids = set(visible_ids[: visible_ids.index(target_id) + 1])
    return [
        _eprint_id(row)
        for row in visible_rows
        if _eprint_id(row) in eligible_ids and not bool(row.get("selected", False))
    ]


def _archive_review_rows(
    rows: list[dict],
    archive_ids: list[str],
    candidates_path: Path,
    archived_path: Path,
    state_path: Path,
    selected_path: Path | None = None,
    raw_path: Path | None = None,
) -> tuple[int, int]:
    selected_path = selected_path or _sibling_data_path(archived_path, "selected.json")
    raw_path = raw_path or _sibling_data_path(archived_path, "papers_raw.json")
    archive_id_set = {str(eprint_id).strip() for eprint_id in archive_ids if str(eprint_id).strip()}
    normalized = dedupe_papers([_normalize_row(row) for row in rows])
    selected_keys = paper_key_set(_load_papers(selected_path))
    archived_at = datetime.now(timezone.utc).isoformat()
    to_archive = [
        {**row, "selected": False, "archived_at": archived_at}
        for row in normalized
        if _eprint_id(row) in archive_id_set and not row.get("selected") and paper_key(row) not in selected_keys
    ]
    remaining = [row for row in normalized if _eprint_id(row) not in {_eprint_id(paper) for paper in to_archive}]
    merged_archived = _merge_unique_by_eprint_id(_load_papers(archived_path), to_archive)
    candidate_keys = paper_key_set(remaining)
    merged_archived = remove_paper_keys(merged_archived, selected_keys | candidate_keys)
    archived_keys = paper_key_set(merged_archived)
    _write_papers(candidates_path, remaining)
    _write_papers(state_path, remaining)
    _write_papers(archived_path, merged_archived)
    _write_if_present(raw_path, remove_paper_keys(_load_papers(raw_path), selected_keys | candidate_keys | archived_keys))
    return len(to_archive), len(remaining)


def _reconcile_visible_status_files(
    candidates_path: Path,
    selected_path: Path,
    archived_path: Path,
    state_path: Path,
    raw_path: Path = RAW_PAPERS,
) -> None:
    reconciled = reconcile_status_lists(
        {
            "selected": _load_papers(selected_path),
            "review_candidates": _load_papers(candidates_path),
            "archived": _load_papers(archived_path),
            "raw": _load_papers(raw_path),
        }
    )
    _write_if_changed(selected_path, reconciled["selected"])
    _write_if_changed(candidates_path, reconciled["review_candidates"])
    _write_if_changed(archived_path, reconciled["archived"])
    _write_if_changed(raw_path, reconciled["raw"])
    _write_if_changed(state_path, reconciled["review_candidates"])


def _write_if_changed(path: Path, papers: list[dict]) -> None:
    current = _load_papers(path)
    if current != papers:
        _write_papers(path, papers)


def _inject_style() -> None:
    st.markdown(
        """
        <style>
        [data-testid="stMarkdownContainer"],
        [data-testid="stText"],
        [data-testid="stExpander"] {
            overflow-wrap: anywhere;
            word-break: break-word;
        }
        .paper-direction {
            font-weight: 700;
            color: #0f766e;
            line-height: 1.25;
            padding-top: 0.1rem;
        }
        .paper-id {
            color: #64748b;
            font-size: 0.78rem;
            line-height: 1.25;
            margin-top: 0.2rem;
        }
        .paper-right {
            text-align: right;
            font-size: 0.9rem;
            line-height: 1.45;
        }
        .paper-right a {
            white-space: nowrap;
        }
        div[class*="st-key-review_action_bar"] {
            position: fixed;
            left: 0;
            right: 0;
            bottom: 0;
            z-index: 999;
            padding: 0.7rem 1.25rem 0.85rem;
            border-top: 1px solid #cbd5e1;
            background: rgba(255, 255, 255, 0.96);
            box-shadow: 0 -8px 24px rgba(15, 23, 42, 0.12);
            backdrop-filter: blur(8px);
        }
        div[class*="st-key-selected_card_"] {
            background: #ecfdf5;
            border-radius: 0.5rem;
            outline: 2px solid #86efac;
            outline-offset: 2px;
        }
        div[class*="st-key-preview_card_"] {
            background: #fff7ed;
            border-radius: 0.5rem;
            outline: 2px solid #f97316;
            outline-offset: 2px;
        }
        .archive-preview-label {
            display: inline-block;
            margin-bottom: 0.35rem;
            padding: 0.15rem 0.45rem;
            border-radius: 0.35rem;
            background: #fed7aa;
            color: #9a3412;
            font-size: 0.78rem;
            font-weight: 700;
        }
        .eprint-action-spacer {
            height: 5.75rem;
        }
        .archive-button-offset {
            height: 1.15rem;
        }
        .prefilter-keyword-wrap {
            display: flex;
            flex-wrap: wrap;
            align-items: flex-start;
            gap: 0.18rem 0.28rem;
            margin: -0.15rem 0 0.28rem;
            padding-top: 0.15rem;
        }
        .prefilter-keyword-pill {
            position: relative;
            display: inline-flex;
            align-items: center;
            width: fit-content;
            min-height: 1.28rem;
            padding: 0.13rem 0.74rem 0.13rem 0.4rem;
            border-radius: 0.35rem;
            border: 1px solid #cbd5e1;
            background: #f8fafc;
            color: #334155;
            font-size: 0.72rem;
            line-height: 1.05;
            white-space: nowrap;
        }
        .prefilter-keyword-delete {
            position: absolute;
            top: -0.23rem;
            right: -0.18rem;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            width: 0.76rem;
            height: 0.76rem;
            border-radius: 999px;
            border: 1px solid #cbd5e1;
            background: #ffffff;
            color: #475569;
            line-height: 1;
            text-decoration: none !important;
            text-decoration-line: none !important;
            z-index: 1;
        }
        .prefilter-keyword-delete::before,
        .prefilter-keyword-delete::after {
            content: "";
            position: absolute;
            width: 0.42rem;
            height: 1px;
            border-radius: 999px;
            background: #64748b;
            left: 50%;
            top: 50%;
            transform-origin: center;
        }
        .prefilter-keyword-delete::before {
            transform: translate(-50%, -50%) rotate(45deg);
        }
        .prefilter-keyword-delete::after {
            transform: translate(-50%, -50%) rotate(-45deg);
        }
        .prefilter-keyword-delete:hover {
            border-color: #64748b;
            background: #f1f5f9;
            color: #0f172a;
            text-decoration: none !important;
            text-decoration-line: none !important;
        }
        .prefilter-keyword-delete:hover::before,
        .prefilter-keyword-delete:hover::after {
            background: #334155;
        }
        .prefilter-keyword-add {
            display: inline-flex;
            align-items: center;
            justify-content: center;
            width: 1.28rem;
            height: 1.28rem;
            border-radius: 999px;
            border: 1px solid #cbd5e1;
            background: #f8fafc;
            color: #334155;
            font-size: 0.86rem;
            line-height: 1;
            font-weight: 700;
            text-decoration: none !important;
            text-decoration-line: none !important;
        }
        .prefilter-keyword-add:hover {
            border-color: #64748b;
            color: #0f172a;
            background: #f1f5f9;
            text-decoration: none !important;
            text-decoration-line: none !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    components.html(
        """
        <script>
        (function() {
            const handler = function(e) {
                if ((e.key || '').toLowerCase() !== 'c' || e.altKey) return;
                const tag = (e.target && e.target.tagName || '').toLowerCase();
                if (tag === 'input' || tag === 'textarea' || (e.target && e.target.isContentEditable)) return;
                e.stopImmediatePropagation();
            };
            const suppressClearCachesDialog = function() {
                const doc = window.parent.document;
                doc.querySelectorAll('[role="dialog"], [data-testid="stModal"]').forEach(function(node) {
                    if ((node.innerText || '').includes('Clear caches')) {
                        node.remove();
                    }
                });
            };
            const rememberScroll = function() {
                try {
                    window.parent.sessionStorage.setItem('eprintFlowScrollY', String(window.parent.scrollY || 0));
                } catch (err) {}
            };
            const restoreScroll = function() {
                let value = null;
                try {
                    value = window.parent.sessionStorage.getItem('eprintFlowScrollY');
                } catch (err) {}
                if (!value) return;
                const y = Number(value);
                if (!Number.isFinite(y)) return;
                const scrollBack = function() {
                    window.parent.scrollTo({top: y, left: 0, behavior: 'instant'});
                };
                window.parent.requestAnimationFrame(scrollBack);
                window.parent.setTimeout(scrollBack, 120);
                window.parent.setTimeout(function() {
                    scrollBack();
                    try {
                        window.parent.sessionStorage.removeItem('eprintFlowScrollY');
                    } catch (err) {}
                }, 500);
            };
            const prefilterClickHandler = function(e) {
                const target = e.target && e.target.closest
                    ? e.target.closest('.prefilter-keyword-delete, .prefilter-keyword-add')
                    : null;
                if (!target) return;
                rememberScroll();
                if (target.classList.contains('prefilter-keyword-delete')) {
                    const pill = target.closest('.prefilter-keyword-pill');
                    if (pill) pill.remove();
                }
            };
            if (!window.parent.__eprintFlowCopyHandlerInstalled) {
                window.parent.__eprintFlowCopyHandlerInstalled = true;
                window.parent.addEventListener('keydown', handler, true);
            }
            if (!window.parent.__eprintFlowPrefilterClickHandlerInstalled) {
                window.parent.__eprintFlowPrefilterClickHandlerInstalled = true;
                window.parent.document.addEventListener('click', prefilterClickHandler, true);
            }
            if (!window.parent.__eprintFlowClearCachesObserverInstalled) {
                window.parent.__eprintFlowClearCachesObserverInstalled = true;
                new window.parent.MutationObserver(suppressClearCachesDialog).observe(
                    window.parent.document.body,
                    {childList: true, subtree: true}
                );
            }
            suppressClearCachesDialog();
            restoreScroll();
        })();
        </script>
        """,
        height=0,
    )


def _widget_key(prefix: str, paper: dict) -> str:
    safe_id = str(paper.get("eprint_id", "")).replace("/", "_").replace(" ", "_")
    return f"{prefix}_{safe_id}"


def _paper_text_list(value: object) -> str:
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value or "")


def _short_summary(value: object, max_chars: int = 100) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def _remove_prefilter_keyword(keywords: list[str], keyword: str) -> list[str]:
    return [item for item in keywords if item != keyword]


def _add_prefilter_keyword(keywords: list[str], keyword: str) -> list[str]:
    return normalize_prefilter_keywords([*keywords, keyword])


def _prefilter_action_url(action: str, value: str = "1") -> str:
    return f"?{action}={urllib.parse.quote(value, safe='')}"


def _query_param_value(name: str) -> str:
    value = st.query_params.get(name, "")
    if isinstance(value, list):
        return str(value[0] if value else "")
    return str(value or "")


def _clear_prefilter_query_params() -> None:
    for key in ("delete_prefilter_keyword", "show_prefilter_keyword_add"):
        if key in st.query_params:
            del st.query_params[key]


def _prefilter_keywords_markup(keywords: list[str]) -> str:
    chips = []
    for keyword in keywords:
        escaped_keyword = html.escape(keyword)
        delete_url = html.escape(_prefilter_action_url("delete_prefilter_keyword", keyword), quote=True)
        delete_title = html.escape(f"删除关键词：{keyword}", quote=True)
        chips.append(
            '<span class="prefilter-keyword-pill">'
            f'<span class="prefilter-keyword-text">{escaped_keyword}</span>'
            f'<a class="prefilter-keyword-delete" href="{delete_url}" title="{delete_title}" '
            f'aria-label="{delete_title}" target="_self"></a>'
            "</span>"
        )
    add_url = html.escape(_prefilter_action_url("show_prefilter_keyword_add"), quote=True)
    chips.append(f'<a class="prefilter-keyword-add" href="{add_url}" title="新增 Local prefilter 关键词" target="_self">+</a>')
    return '<div class="prefilter-keyword-wrap">' + "".join(chips) + "</div>"


def _prefilter_keyword_input_key() -> str:
    version = int(st.session_state.get("prefilter_keyword_input_version", 0))
    return f"prefilter_keyword_new_{version}"


def _reset_prefilter_keyword_input() -> None:
    st.session_state.prefilter_keyword_input_version = int(
        st.session_state.get("prefilter_keyword_input_version", 0)
    ) + 1


def _render_prefilter_keywords_editor(keywords: list[str], interest_direction: str) -> None:
    delete_keyword = urllib.parse.unquote(_query_param_value("delete_prefilter_keyword")).strip()
    if delete_keyword:
        save_prefilter_keywords(_remove_prefilter_keyword(keywords, delete_keyword), interest_direction)
        st.session_state.prefilter_keyword_notice = f"已删除关键词：{delete_keyword}"
        _clear_prefilter_query_params()
        st.rerun()

    if _query_param_value("show_prefilter_keyword_add"):
        st.session_state.show_prefilter_keyword_add = True
        _clear_prefilter_query_params()
        st.rerun()

    notice = st.session_state.pop("prefilter_keyword_notice", None)
    if notice:
        st.success(notice)

    if not keywords:
        st.caption("Local prefilter keywords: 尚未生成。点击 Save 后会向 AI 请求关键词列表。")
    else:
        st.caption(f"Local prefilter keywords ({len(keywords)}):")

    st.markdown(_prefilter_keywords_markup(keywords), unsafe_allow_html=True)

    if st.session_state.get("show_prefilter_keyword_add"):
        input_key = _prefilter_keyword_input_key()
        input_col, add_col, cancel_col = st.columns([5, 1, 1], vertical_alignment="bottom")
        input_col.text_input(
            "新增 Local prefilter 关键词",
            key=input_key,
            label_visibility="collapsed",
            placeholder="Add keyword",
        )
        if add_col.button("Add", key="prefilter_keyword_add_submit", use_container_width=True):
            new_keywords = _add_prefilter_keyword(keywords, st.session_state.get(input_key, ""))
            if new_keywords == normalize_prefilter_keywords(keywords):
                st.warning("请输入一个新的有效关键词。")
            else:
                save_prefilter_keywords(new_keywords, interest_direction)
                st.session_state.show_prefilter_keyword_add = False
                _reset_prefilter_keyword_input()
                st.session_state.prefilter_keyword_notice = "已新增 Local prefilter 关键词。"
                st.rerun()
        if cancel_col.button("Cancel", key="prefilter_keyword_add_cancel", use_container_width=True):
            st.session_state.show_prefilter_keyword_add = False
            _reset_prefilter_keyword_input()
            st.rerun()


def _english_tags(tags: object) -> list[str]:
    if isinstance(tags, str):
        values = [tag.strip() for tag in tags.split(",")]
    elif isinstance(tags, list):
        values = [str(tag).strip() for tag in tags]
    else:
        values = []
    converted = []
    for tag in values:
        if not tag:
            continue
        english = TAG_TRANSLATIONS.get(tag, tag)
        if english not in converted:
            converted.append(english)
    return converted


def _paper_direction(paper: dict) -> str:
    direction = str(paper.get("paper_direction", "") or "").strip()
    if direction:
        return direction
    for tag in _english_tags(paper.get("tags", [])):
        if tag != "ePrint":
            return tag
    return "待判断"


def _link_html(label: str, url: str) -> str:
    if not url:
        return ""
    return f'<a href="{html.escape(url, quote=True)}" target="_blank">{html.escape(label)}</a>'


def _apply_paper_widgets(paper: dict, archive_preview: bool = False) -> tuple[dict, bool]:
    eprint_id = paper.get("eprint_id", "")
    title = paper.get("title", "")
    authors = _paper_text_list(paper.get("authors", []))
    updated = paper.get("updated", "")
    match_level = paper.get("match_level", "Weak Match")
    relevance_score = int(paper.get("relevance_score", 0) or 0)
    paper_direction = _paper_direction(paper)
    selected_key = _widget_key("selected", paper)
    selected = bool(st.session_state.get(selected_key, paper.get("selected", False)))

    if archive_preview:
        card_prefix = "preview_card"
    elif selected:
        card_prefix = "selected_card"
    else:
        card_prefix = "card"
    archive_to_here = False
    with st.container(border=True, key=_widget_key(card_prefix, paper)):
        if archive_preview:
            st.markdown('<span class="archive-preview-label">Archive preview</span>', unsafe_allow_html=True)
        direction_col, main_col, meta_col, pick_col = st.columns([1.25, 6.4, 2.1, 1.0], vertical_alignment="top")
        with direction_col:
            st.markdown(
                f"<div class='paper-direction'>{html.escape(paper_direction)}</div>"
                f"<div class='paper-id'>{html.escape(str(eprint_id))}</div>",
                unsafe_allow_html=True,
            )
        with main_col:
            st.markdown(f"**{title}**")
            if authors:
                st.caption(authors)

            summary = _short_summary(paper.get("chinese_summary", ""))
            if summary:
                st.markdown(f"**中文总结**  \n{summary}")
            tags_value = paper.get("tags_text", "") or _paper_text_list(_english_tags(paper.get("tags", [])))
            tags_text = st.text_input(
                "Tags",
                value=str(tags_value),
                key=_widget_key("tags", paper),
            )

            links = " · ".join(
                link
                for link in [
                    _link_html("ePrint 页面", str(paper.get("paper_url", "") or "")),
                    _link_html("PDF", str(paper.get("pdf_url", "") or "")),
                ]
                if link
            )
        with meta_col:
            meta_parts = [
                f"<strong>Match</strong> {html.escape(str(match_level))}",
                f"<strong>Score</strong> {relevance_score}",
            ]
            if updated:
                meta_parts.append(html.escape(str(updated)))
            if links:
                meta_parts.append(links)
            st.markdown(
                "<div class='paper-right'>"
                + "<br>".join(meta_parts)
                + "</div>",
                unsafe_allow_html=True,
            )
        with pick_col:
            if st.button(
                "取消收录" if selected else "收录",
                use_container_width=True,
                key=_widget_key("toggle_selected", paper),
            ):
                st.session_state[selected_key] = not selected
                st.rerun()
            selected = bool(st.session_state.get(selected_key, selected))
            st.markdown(
                '<div class="archive-button-offset"></div>',
                unsafe_allow_html=True,
            )
            archive_to_here = st.button(
                "归档到此",
                help="预览归档当前可见列表顶部到这篇之间未收录的论文。",
                use_container_width=True,
                key=_widget_key("archive_to", paper),
            )

    return (
        {
            **paper,
            "selected": selected,
            "paper_direction": paper_direction,
            "chinese_summary": summary,
            "match_level": match_level,
            "relevance_score": relevance_score,
            "tags_text": tags_text,
            "note": str(paper.get("note", "") or ""),
        },
        archive_to_here,
    )


def _paper_from_widget_state(paper: dict) -> dict:
    updated = dict(paper)
    value_keys = {
        "selected": _widget_key("selected", paper),
        "tags_text": _widget_key("tags", paper),
    }
    for field, key in value_keys.items():
        if key in st.session_state:
            updated[field] = st.session_state[key]
    return updated


def _save_current_review_state(
    papers: list[dict],
    candidates_path: Path,
    selected_path: Path,
    state_path: Path,
) -> int:
    rows = [_paper_from_widget_state(paper) for paper in papers]
    selected_count, _ = _save_review_rows(rows, candidates_path, selected_path, state_path)
    st.session_state.papers = [row for row in rows if not bool(row.get("selected", False))]
    return selected_count


def _workflow_tab() -> None:
    import time as _time

    st.subheader("Daily Flow")
    raw_count = _paper_count(RAW_PAPERS)
    fetched_total = _paper_count(FETCHED_PAPERS)
    raw_date_range = _raw_paper_date_range(RAW_PAPERS)
    latest_fetch_summary = _latest_fetch_summary()
    candidate_count = _paper_count(REVIEW_CANDIDATES)
    selected_count = _paper_count(SELECTED)
    archived_count = _paper_count(ARCHIVED)
    st.caption(f"All fetched papers: {fetched_total}")
    if latest_fetch_summary:
        st.caption(latest_fetch_summary)
    raw_col, candidate_col, selected_col, archived_col = st.columns(4)
    with raw_col:
        st.metric("Raw papers", raw_count)
        if raw_date_range:
            st.caption(f"Paper dates: {raw_date_range}")
    with candidate_col:
        st.metric("Review candidates", candidate_count)
    with selected_col:
        st.metric("Selected", selected_count)
    with archived_col:
        st.metric("Archived", archived_count)

    if st.session_state.pop("fetch_success", None):
        st.success(st.session_state.pop("fetch_success_message", "Fetched ePrint papers."))

    if st.button("Fetch ePrint", type="primary"):
        try:
            with st.spinner("Fetching recent ePrint papers..."):
                papers = fetch_recent_papers()
            _clear_loaded_candidates()
            st.session_state.fetch_success = True
            st.session_state.fetch_success_message = (
                f"Fetched {len(papers)} new papers. Raw papers now has {_paper_count(RAW_PAPERS)} unscreened papers."
            )
            st.rerun()
        except Exception as exc:
            st.error(f"Fetch failed: {exc}")

    if "saved_interest_direction" not in st.session_state:
        st.session_state.saved_interest_direction = _load_interest_direction()
    if "interest_direction" not in st.session_state:
        st.session_state.interest_direction = st.session_state.saved_interest_direction
    st.session_state.setdefault("ai_job", None)

    if st.session_state.pop("ai_success", None):
        st.success(st.session_state.pop("ai_success_message", "AI screening completed."))

    st.divider()
    st.subheader("感兴趣方向")
    st.text_area(
        "只写你关心的方向、主题、关键词或排除偏好；Prompt 会自动组装筛选规则。",
        height=150,
        key="interest_direction",
    )
    interest_direction = st.session_state.get("interest_direction", DEFAULT_INTEREST_DIRECTION)
    saved_interest_direction = st.session_state.get("saved_interest_direction", DEFAULT_INTEREST_DIRECTION)
    interest_changed = interest_direction.strip() != saved_interest_direction.strip()

    if st.button("Save", type="primary", disabled=not interest_changed):
        was_interest_changed = interest_changed
        prompt_text = build_ai_ranking_prompt(interest_direction=interest_direction)
        INTEREST_DIRECTION.parent.mkdir(parents=True, exist_ok=True)
        INTEREST_DIRECTION.write_text(interest_direction.strip() + "\n", encoding="utf-8")
        AI_PROMPT.parent.mkdir(parents=True, exist_ok=True)
        AI_PROMPT.write_text(prompt_text + "\n", encoding="utf-8")
        st.session_state.saved_interest_direction = interest_direction.strip()
        saved_interest_direction = interest_direction.strip()
        interest_changed = False

        should_refresh_keywords = was_interest_changed or not load_prefilter_keywords(
            interest_direction=saved_interest_direction
        )
        if should_refresh_keywords:
            try:
                settings = load_settings()
                with st.spinner("Generating local prefilter keywords..."):
                    keywords = generate_prefilter_keywords(interest_direction, settings=settings)
                save_prefilter_keywords(keywords, interest_direction)
                st.success(f"Saved interest, prompt, and {len(keywords)} local prefilter keywords.")
                st.rerun()
            except Exception as exc:
                st.error(f"Saved interest and prompt, but keyword generation failed: {exc}")
        else:
            st.success("Interest, prompt, and local prefilter keywords are already up to date.")

    if interest_changed:
        st.warning("感兴趣方向已修改。点击 Save 后会更新本地 Prompt 和 Local prefilter 关键词。")

    keywords = load_prefilter_keywords(interest_direction=saved_interest_direction) or []
    _render_prefilter_keywords_editor(keywords, saved_interest_direction)

    prompt_text = _load_prompt_preview(saved_interest_direction)
    st.session_state.ai_prompt = prompt_text

    ai_job = st.session_state.get("ai_job")
    thread = ai_job.get("thread") if isinstance(ai_job, dict) else None
    thread_alive = thread is not None and thread.is_alive()

    # Handle completion
    if isinstance(ai_job, dict) and ai_job.get("done"):
        if thread is not None:
            thread.join(timeout=0)
        st.session_state.ai_job = None
        if ai_job.get("error"):
            err_msg = str(ai_job["error"])
            if "stop" in err_msg.lower() or "cancel" in err_msg.lower() or "中断" in err_msg:
                st.warning(f"AI 筛选已终止。")
            else:
                st.error(f"AI screening failed: {err_msg}")
        else:
            papers = ai_job.get("result") or []
            _clear_loaded_candidates()
            st.session_state.ai_success = True
            st.session_state.ai_success_message = f"AI ranked {len(papers)} papers. {ai_level_counts(papers)}"
            st.rerun()

    st.divider()
    st.subheader("Prompt 预览")
    st.text_area(
        "AI 筛选时会把这段 Prompt 和抓取到的论文 JSON 一起发送给 API；你可以先审核规则。",
        prompt_text,
        height=340,
        disabled=True,
    )

    st.divider()
    if thread_alive:
        progress = ai_job.get("progress") or {}
        message = progress.get("message") or "AI 筛选中..."
        done = float(progress.get("done") or 0)
        total = int(progress.get("total") or 0)
        kept = int(progress.get("kept") or 0)
        st.info(f"{message} 已保留 {kept} 篇。点击「停止筛选」会在当前批次完成后终止。")
        if total > 0:
            ratio = min(max(done / total, 0.0), 1.0)
            st.progress(ratio, text=f"{int(ratio * 100)}%")
        if st.button("停止筛选", type="secondary"):
            ai_job["cancel_event"].set()
            st.rerun()
        _time.sleep(1.5)
        st.rerun()
    else:
        disabled_reason = ""
        if not RAW_PAPERS.exists():
            disabled_reason = "请先 Fetch ePrint。"
        elif raw_count == 0:
            disabled_reason = "没有新的论文需要筛选。"
        elif interest_changed:
            disabled_reason = "感兴趣方向已修改，请先 Save。"
        if disabled_reason:
            st.caption(f"AI 筛选暂不可用：{disabled_reason}")
        if st.button(
            "AI 筛选",
            type="primary",
            disabled=bool(disabled_reason),
        ):
            settings = load_settings()
            job = {
                "cancel_event": threading.Event(),
                "done": False,
                "result": None,
                "error": None,
                "progress": None,
                "thread": None,
            }

            def _progress(done: float, total: int, kept: int, msg: str) -> None:
                job["progress"] = {
                    "done": done,
                    "total": total,
                    "kept": kept,
                    "message": msg,
                }

            def _run_screening() -> None:
                try:
                    if not load_prefilter_keywords(interest_direction=saved_interest_direction):
                        generated = generate_prefilter_keywords(saved_interest_direction, settings=settings)
                        save_prefilter_keywords(generated, saved_interest_direction)
                    papers = rank_papers_with_ai(
                        input_path=RAW_PAPERS,
                        output_path=REVIEW_CANDIDATES,
                        interest_direction=saved_interest_direction,
                        settings=settings,
                        progress_callback=_progress,
                        cancel_check=job["cancel_event"].is_set,
                    )
                    _clear_raw_papers()
                    job["result"] = papers
                    job["error"] = None
                except Exception as exc:
                    job["result"] = None
                    job["error"] = str(exc)
                finally:
                    job["done"] = True

            thread = threading.Thread(target=_run_screening, daemon=True)
            job["thread"] = thread
            st.session_state.ai_job = job
            thread.start()
            st.rerun()


def _review_tab(candidates_path: Path, selected_path: Path, archived_path: Path, state_path: Path) -> None:
    st.subheader("Review Papers")
    if not candidates_path.exists():
        st.info("No candidates yet. Fetch papers and run AI screening in the Flow tab first.")
        return

    if st.session_state.pop("review_success", None):
        st.success(st.session_state.pop("review_success_message", "Review state saved."))
    if st.session_state.pop("review_warning", None):
        st.warning(st.session_state.pop("review_warning_message", "No papers to archive."))

    if "papers" not in st.session_state:
        st.session_state.papers = _load_candidates(candidates_path)
    st.session_state.setdefault("archive_preview_ids", [])

    papers = st.session_state.papers
    levels = ["Strong Match", "Possible Match", "Weak Match"]
    filter_col, search_col = st.columns([1, 2])
    with filter_col:
        selected_levels = st.multiselect("Match level", levels, default=levels)
    with search_col:
        query = st.text_input("Search title / abstract / tag", "")

    filtered = []
    query_lower = query.lower().strip()
    for paper in papers:
        haystack = " ".join(
            [
                str(paper.get("title", "")),
                str(paper.get("abstract", "")),
                str(paper.get("paper_direction", "")),
                str(paper.get("tags_text", "")),
                str(paper.get("category", "")),
                str(paper.get("reason", "")),
            ]
        ).lower()
        if paper.get("match_level") in selected_levels and (not query_lower or query_lower in haystack):
            filtered.append(paper)

    st.caption(f"{len(filtered)} shown / {len(papers)} total")
    if not filtered:
        st.info("No papers match the current filters.")
        return

    preview_ids = set(st.session_state.get("archive_preview_ids") or [])
    if preview_ids:
        st.warning(f"Previewing {len(preview_ids)} papers for archive. Confirm or cancel in the floating action bar.")

    edited = []
    archive_target_id = ""
    for paper in filtered:
        row, archive_to_here = _apply_paper_widgets(paper, archive_preview=_eprint_id(paper) in preview_ids)
        edited.append(row)
        if archive_to_here:
            archive_target_id = _eprint_id(row)
    edited_by_id = {row["eprint_id"]: row for row in edited}
    merged = []
    for paper in papers:
        if paper["eprint_id"] in edited_by_id:
            merged.append({**paper, **edited_by_id[paper["eprint_id"]]})
        else:
            merged.append(paper)

    st.session_state.papers = merged
    if archive_target_id:
        visible_rows = [edited_by_id.get(_eprint_id(paper), paper) for paper in filtered]
        archive_ids = _archive_preview_ids(visible_rows, archive_target_id)
        if archive_ids:
            st.session_state.archive_preview_ids = archive_ids
            st.rerun()
        else:
            st.session_state.review_warning = True
            st.session_state.review_warning_message = (
                "No unselected visible papers from the top of the current list to that paper."
            )
            st.rerun()

    st.markdown('<div class="eprint-action-spacer"></div>', unsafe_allow_html=True)
    with st.container(key="review_action_bar"):
        if preview_ids:
            confirm_col, cancel_col, info_col = st.columns([1.2, 1.2, 5], vertical_alignment="center")
            with confirm_col:
                if st.button("Confirm archive", type="primary", use_container_width=True, key="confirm_archive"):
                    archived_count, remaining_count = _archive_review_rows(
                        merged,
                        list(preview_ids),
                        candidates_path,
                        archived_path,
                        state_path,
                        selected_path,
                        RAW_PAPERS,
                    )
                    remaining_ids = {
                        _eprint_id(paper)
                        for paper in _load_papers(candidates_path)
                    }
                    st.session_state.papers = [
                        paper for paper in merged if _eprint_id(paper) in remaining_ids
                    ]
                    st.session_state.archive_preview_ids = []
                    st.session_state.review_success = True
                    st.session_state.review_success_message = (
                        f"Archived {archived_count} papers. {remaining_count} candidates remain."
                    )
                    st.rerun()
            with cancel_col:
                if st.button("Cancel archive", use_container_width=True, key="cancel_archive"):
                    st.session_state.archive_preview_ids = []
                    st.rerun()
            with info_col:
                st.caption("Archive preview is highlighted above. Selected papers are never archived.")
        else:
            save_col, info_col = st.columns([1.2, 6.2], vertical_alignment="center")
            with save_col:
                if st.button("Save", type="primary", use_container_width=True, key="save_review_floating"):
                    selected_count, remaining_count = _save_review_rows(
                        merged,
                        candidates_path,
                        selected_path,
                        state_path,
                        archived_path,
                        RAW_PAPERS,
                    )
                    remaining_ids = {
                        _eprint_id(paper)
                        for paper in _load_papers(candidates_path)
                    }
                    st.session_state.papers = [
                        paper for paper in merged if _eprint_id(paper) in remaining_ids
                    ]
                    st.session_state.review_success = True
                    st.session_state.review_success_message = (
                        f"Saved {selected_count} selected papers. {remaining_count} candidates remain."
                    )
                    st.rerun()
            with info_col:
                st.caption("Save moves selected papers out of candidates. Use a paper card's 归档到此 button to preview an archive range.")


def _readonly_paper_card(paper: dict) -> None:
    eprint_id = paper.get("eprint_id", "")
    title = paper.get("title", "")
    authors = _paper_text_list(paper.get("authors", []))
    match_level = paper.get("match_level", "")
    relevance_score = int(paper.get("relevance_score", 0) or 0)
    links = " · ".join(
        link
        for link in [
            _link_html("ePrint 页面", str(paper.get("paper_url", "") or "")),
            _link_html("PDF", str(paper.get("pdf_url", "") or "")),
        ]
        if link
    )
    tags = _paper_text_list(_english_tags(paper.get("tags", [])))
    with st.container(border=True):
        main_col, meta_col = st.columns([5, 2], vertical_alignment="top")
        with main_col:
            st.markdown(f"**{title}**")
            if authors:
                st.caption(authors)
            summary = _short_summary(paper.get("chinese_summary", ""))
            if summary:
                st.markdown(f"**中文总结**  \n{summary}")
            if tags:
                st.caption(f"Tags: {tags}")
        with meta_col:
            meta_parts = [
                html.escape(str(eprint_id)),
                f"<strong>Match</strong> {html.escape(str(match_level))}",
                f"<strong>Score</strong> {relevance_score}",
            ]
            if links:
                meta_parts.append(links)
            st.markdown(
                "<div class='paper-right'>"
                + "<br>".join(meta_parts)
                + "</div>",
                unsafe_allow_html=True,
            )


def _selected_tab(selected_path: Path) -> None:
    st.subheader("Selected Papers")
    papers = _load_papers(selected_path)
    st.metric("Selected papers", len(papers))
    if not papers:
        st.info("No selected papers yet. Pick papers in Review and click Save.")
        return

    query = st.text_input("Search selected papers", "")
    query_lower = query.lower().strip()
    filtered = []
    for paper in papers:
        haystack = " ".join(
            [
                str(paper.get("title", "")),
                str(paper.get("abstract", "")),
                str(paper.get("paper_direction", "")),
                _paper_text_list(paper.get("authors", [])),
                _paper_text_list(paper.get("tags", [])),
                str(paper.get("category", "")),
            ]
        ).lower()
        if not query_lower or query_lower in haystack:
            filtered.append(paper)

    st.caption(f"{len(filtered)} shown / {len(papers)} total")
    for paper in filtered:
        _readonly_paper_card(paper)


def _import_tab() -> None:
    st.subheader("Import")
    selected_count = _paper_count(SELECTED)
    st.metric("Selected papers", selected_count)

    st.info("Dry run 只预览将要导入的论文，不会写入 Zotero 或 Obsidian。建议正式导入前先运行一次。")
    execute = st.checkbox("Enable Zotero write", help="勾选后才允许写入 Zotero；Obsidian 写入不需要勾选。")

    dry_col, obsidian_col, zotero_col = st.columns(3, vertical_alignment="top")
    with dry_col:
        if st.button("Dry run", use_container_width=True):
            try:
                papers, _ = import_to_zotero(dry_run=True)
                st.success(f"{len(papers)} selected papers would be imported.")
                for paper in papers[:20]:
                    st.write(f"- {paper.get('eprint_id')} {paper.get('title')} [{paper.get('match_level')}]")
                if len(papers) > 20:
                    st.write(f"...and {len(papers) - 20} more.")
            except Exception as exc:
                st.error(f"Dry run failed: {exc}")

    with obsidian_col:
        if st.button("Write Obsidian", use_container_width=True, disabled=selected_count == 0):
            try:
                written = update_obsidian()
                st.success(f"Wrote {len(written)} Obsidian files.")
            except Exception as exc:
                st.error(f"Obsidian update failed: {exc}")

    with zotero_col:
        if st.button("Write Zotero + Obsidian", use_container_width=True, disabled=not execute or selected_count == 0):
            try:
                with st.spinner("Writing Zotero and Obsidian..."):
                    papers, zotero_keys = import_to_zotero(dry_run=False)
                    written = update_obsidian(selected_papers=papers, zotero_keys=zotero_keys)
                st.success(f"Updated {len(zotero_keys)} Zotero items and wrote {len(written)} Obsidian files.")
            except Exception as exc:
                st.error(f"Import failed: {exc}")


def _settings_tab() -> None:
    st.subheader("Settings")
    settings = load_settings()

    with st.form("settings_form"):
        st.markdown("#### Zotero")
        zotero_col1, zotero_col2 = st.columns([1, 2])
        with zotero_col1:
            library_type = st.selectbox(
                "Library type",
                ["user", "group"],
                index=0 if settings.zotero_library_type != "group" else 1,
            )
        with zotero_col2:
            library_id = st.text_input("Library ID", value=settings.zotero_library_id)
        zotero_api_key = st.text_input("Zotero API key", value=settings.zotero_api_key, type="password")

        st.markdown("#### AI")
        ai_base_url = st.text_input("AI base URL", value=settings.ai_base_url)
        ai_api_key = st.text_input("AI API key", value=settings.ai_api_key, type="password")
        ai_model = st.selectbox(
            "AI model",
            AI_MODEL_OPTIONS,
            index=AI_MODEL_OPTIONS.index(settings.ai_model)
            if settings.ai_model in AI_MODEL_OPTIONS
            else AI_MODEL_OPTIONS.index(DEFAULT_AI_MODEL),
        )
        ai_timeout_seconds = st.number_input(
            "AI timeout seconds",
            min_value=30,
            max_value=900,
            value=settings.ai_timeout_seconds or DEFAULT_AI_TIMEOUT_SECONDS,
            step=30,
        )
        st.markdown("#### Obsidian")
        obsidian_vault = st.text_input(
            "Vault path",
            value=settings.obsidian_vault,
            help="Obsidian 待读清单会写入该 vault 下的 论文待阅读 目录。",
        )

        submitted = st.form_submit_button("Save settings", type="primary", use_container_width=True)
        if submitted:
            save_settings(
                AppSettings(
                    zotero_library_type=library_type,
                    zotero_library_id=library_id,
                    zotero_api_key=zotero_api_key,
                    ai_base_url=ai_base_url,
                    ai_api_key=ai_api_key,
                    ai_model=ai_model,
                    ai_batch_size=settings.ai_batch_size,
                    ai_timeout_seconds=int(ai_timeout_seconds),
                    ai_prefilter_enabled=True,
                    ai_max_papers=settings.ai_max_papers,
                    ai_abstract_max_chars=settings.ai_abstract_max_chars,
                    ai_full_scan=False,
                    obsidian_vault=obsidian_vault,
                )
            )
            st.success("Settings saved to local/.env")

    current = load_settings()
    st.caption(
        "Current: "
        f"Zotero {current.zotero_library_type}/{current.zotero_library_id or '-'} · "
        f"AI {current.ai_base_url or '-'} · "
        f"Key {mask_secret(current.ai_api_key) or '-'} · "
        f"Model {current.ai_model} · "
        f"Timeout {current.ai_timeout_seconds}s · "
        "Prefilter always on · "
        f"Obsidian {current.obsidian_vault or '-'}"
    )


def main() -> None:
    args = _args()
    candidates_path = Path(args.candidates)
    selected_path = Path(args.selected)
    archived_path = Path(args.archived)
    state_path = Path(args.state)

    st.set_page_config(page_title="ePrint量子速读", layout="wide")
    _reconcile_visible_status_files(candidates_path, selected_path, archived_path, state_path)
    _inject_style()
    st.title("ePrint量子速读")
    flow_page, review_page, selected_page, import_page, settings_page = st.tabs(
        ["Flow", "Review", "Selected", "Import", "Settings"]
    )
    with flow_page:
        _workflow_tab()
    with review_page:
        _review_tab(candidates_path, selected_path, archived_path, state_path)
    with selected_page:
        _selected_tab(selected_path)
    with import_page:
        _import_tab()
    with settings_page:
        _settings_tab()


if __name__ == "__main__":
    main()
