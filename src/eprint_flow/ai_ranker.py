from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import requests

from .config import AppSettings, load_settings
from .jsonio import read_json, write_json
from .paper_dedupe import (
    dedupe_papers,
    merge_unique_papers,
    paper_key,
    paper_key_set,
    papers_from_payload,
)
from .paths import AI_SCREENING_STATE, ARCHIVED, PREFILTER_KEYWORDS, RAW_PAPERS, REVIEW_CANDIDATES, SELECTED
from .ranker import INTEREST_PROFILE, heuristic_rank


MATCH_ORDER = {"Strong Match": 0, "Possible Match": 1, "Weak Match": 2}
_PREFILTER_KEYWORDS_UNSET = object()
AI_INPUT_FIELDS = (
    "eprint_id",
    "title",
    "authors",
    "updated",
    "abstract",
    "category",
)


@dataclass(frozen=True)
class AiScreeningPlan:
    raw_count: int
    prefilter_count: int
    ai_count: int
    batch_count: int
    prefilter_enabled: bool
    full_scan: bool
    max_papers: int
    papers: list[dict[str, Any]]


def build_ai_ranking_prompt(interest_direction: str | None = None) -> str:
    direction = (interest_direction or INTEREST_PROFILE).strip()
    return f"""
筛选 IACR ePrint 论文。只返回 JSON 对象，不要 Markdown，不要解释。

感兴趣方向：
{direction}

规则：
- 输入 paper 只有 eprint_id/title/authors/updated/abstract/category。不要访问链接，不要下载 PDF。
- 只保留和感兴趣方向有明确技术交集的论文。
- Strong Match：标题或摘要直接命中核心兴趣领域。
- Possible Match：主题相邻，但有明确技术交集。
- Weak Match：仅有较弱但具体线索；无具体交集则丢弃。
- 返回字段只允许：eprint_id, paper_direction, chinese_summary, match_level, relevance_score, tags, reason, selected, note。
- paper_direction 是你基于标题和摘要总结的论文方向，不要照抄 ePrint category，用中文短语，8 个汉字以内优先。
- chinese_summary 是对 abstract 的中文简短总结，100 字以下，不要写匹配理由；reason 用中文短语；tags 用英文且包含 "ePrint"；selected=false；note=""。
- 输出摘要必须中文、简洁；tags 必须英文。
- 排序：Strong、Possible、Weak；同级按 relevance_score 降序，再按 updated 降序。

JSON 形状：
{{"count":0,"papers":[{{"eprint_id":"...","paper_direction":"...","chinese_summary":"...","match_level":"Strong Match","relevance_score":90,"tags":["ePrint"],"reason":"...","selected":false,"note":""}}]}}
""".strip()


def build_prefilter_keywords_prompt(interest_direction: str | None = None) -> str:
    direction = (interest_direction or INTEREST_PROFILE).strip()
    return f"""
根据用户的 ePrint 论文兴趣方向，生成用于本地预筛的英文关键词列表。只返回 JSON 对象，不要 Markdown，不要解释。

兴趣方向：
{direction}

要求：
- keywords 是英文技术关键词、缩写、算法名、问题名、方案名或常见同义短语。
- 优先给 IACR ePrint 标题和摘要中可能出现的词，例如 lattice, LWE, FHE, bootstrapping。
- 不要加入过宽泛的词，除非它和用户方向强相关；避免 cryptography, security, protocol 这类泛词。
- 关键词数量 20 到 60 个；全部小写；去重；按重要性排序。

JSON 形状：
{{"keywords":["lattice","lwe","fully homomorphic encryption"]}}
""".strip()


def _chat_endpoint(base_url: str) -> str:
    base = base_url.strip().rstrip("/")
    if not base:
        raise ValueError("AI_BASE_URL is required")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def _strip_code_fence(text: str) -> str:
    content = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        return fenced.group(1).strip()
    return content


def parse_ai_json_response(text: str) -> dict[str, Any]:
    content = _strip_code_fence(text)
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            raise
        payload = json.loads(content[start : end + 1])
    if not isinstance(payload, dict):
        raise ValueError("AI response must be a JSON object")
    return payload


def normalize_prefilter_keywords(payload: Any) -> list[str]:
    if isinstance(payload, dict):
        raw_keywords = payload.get("keywords", [])
    else:
        raw_keywords = payload
    if not isinstance(raw_keywords, list):
        return []

    keywords: list[str] = []
    seen: set[str] = set()
    for item in raw_keywords:
        if isinstance(item, dict):
            value = item.get("keyword") or item.get("term") or item.get("value")
        else:
            value = item
        keyword = re.sub(r"\s+", " ", str(value or "")).strip().lower()
        if len(keyword) < 2 or keyword in seen:
            continue
        seen.add(keyword)
        keywords.append(keyword)
    return keywords[:80]


def save_prefilter_keywords(
    keywords: list[str],
    interest_direction: str,
    path: Path = PREFILTER_KEYWORDS,
) -> None:
    normalized = normalize_prefilter_keywords(keywords)
    write_json(
        path,
        {
            "interest_direction": interest_direction.strip(),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "keywords": normalized,
        },
    )


def load_prefilter_keywords(
    path: Path = PREFILTER_KEYWORDS,
    interest_direction: str | None = None,
) -> list[str] | None:
    if not path.exists():
        return None
    payload = read_json(path, default={})
    if interest_direction is not None and isinstance(payload, dict):
        saved_interest = str(payload.get("interest_direction", "") or "").strip()
        if saved_interest and saved_interest != interest_direction.strip():
            return None
    keywords = normalize_prefilter_keywords(payload)
    return keywords or None


def generate_prefilter_keywords(
    interest_direction: str | None = None,
    settings: AppSettings | None = None,
) -> list[str]:
    app_settings = settings or load_settings()
    prompt = build_prefilter_keywords_prompt(interest_direction)
    content = _call_chat_completion(
        app_settings,
        prompt,
        {"interest_direction": (interest_direction or INTEREST_PROFILE).strip()},
    )
    keywords = normalize_prefilter_keywords(parse_ai_json_response(content))
    if not keywords:
        raise RuntimeError("AI returned no prefilter keywords")
    return keywords


def _call_chat_completion(
    settings: AppSettings,
    prompt: str,
    raw_payload: Any,
    *,
    use_response_format: bool = True,
) -> str:
    if not settings.ai_api_key:
        raise ValueError("AI_API_KEY is required in Settings before AI screening")

    body: dict[str, Any] = {
        "model": settings.ai_model,
        "messages": [
            {
                "role": "system",
                "content": "你严格按用户要求筛选论文，并输出可解析 JSON。",
            },
            {
                "role": "user",
                "content": prompt
                + "\n\n输入论文 JSON：\n"
                + json.dumps(raw_payload, ensure_ascii=False, indent=2),
            },
        ],
        "temperature": 0.1,
        "thinking": {"type": "disabled"},
    }
    if use_response_format:
        body["response_format"] = {"type": "json_object"}

    try:
        response = requests.post(
            _chat_endpoint(settings.ai_base_url),
            headers={
                "Authorization": f"Bearer {settings.ai_api_key}",
                "Content-Type": "application/json",
            },
            json=body,
            timeout=settings.ai_timeout_seconds,
        )
    except requests.Timeout as exc:
        raise RuntimeError(
            f"AI API request timed out after {settings.ai_timeout_seconds}s. "
            "Try a larger timeout in Settings."
        ) from exc
    if response.status_code in {400, 422} and use_response_format:
        return _call_chat_completion(settings, prompt, raw_payload, use_response_format=False)
    if response.status_code >= 400:
        raise RuntimeError(f"AI API failed: {response.status_code} {response.text}")

    data = response.json()
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"AI API returned no choices: {data}")
    message = choices[0].get("message") or {}
    content = message.get("content") or choices[0].get("text") or ""
    if not content:
        raise RuntimeError(f"AI API returned empty content: {data}")
    return str(content)


def _normalize_candidates(raw_payload: Any, ai_payload: dict[str, Any]) -> list[dict[str, Any]]:
    raw_papers = raw_payload["papers"] if isinstance(raw_payload, dict) and "papers" in raw_payload else raw_payload
    raw_by_id = {str(paper.get("eprint_id")): paper for paper in raw_papers if isinstance(paper, dict)}
    papers = ai_payload.get("papers", [])
    if not isinstance(papers, list):
        raise ValueError("AI response field 'papers' must be a list")

    normalized: list[dict[str, Any]] = []
    for paper in papers:
        if not isinstance(paper, dict):
            continue
        eprint_id = str(paper.get("eprint_id", "")).strip()
        if not eprint_id:
            continue
        merged = {**raw_by_id.get(eprint_id, {}), **paper}
        tags = merged.get("tags", [])
        if isinstance(tags, str):
            tags = [tag.strip() for tag in tags.split(",") if tag.strip()]
        if not isinstance(tags, list):
            tags = []
        tags = [str(tag).strip() for tag in tags if str(tag).strip()]
        if "ePrint" not in tags:
            tags.insert(0, "ePrint")
        merged["tags"] = tags
        merged["paper_direction"] = _paper_direction(merged.get("paper_direction", ""), tags)
        merged["chinese_summary"] = _truncate_text(merged.get("chinese_summary", ""), 100)
        merged["match_level"] = str(merged.get("match_level", "Weak Match") or "Weak Match")
        if merged["match_level"] not in MATCH_ORDER:
            merged["match_level"] = "Weak Match"
        merged["relevance_score"] = int(merged.get("relevance_score", 0) or 0)
        merged["reason"] = str(merged.get("reason", "") or "").strip()
        merged["selected"] = bool(merged.get("selected", False))
        merged["note"] = str(merged.get("note", "") or "")
        normalized.append(merged)

    normalized.sort(key=lambda item: str(item.get("updated", "")), reverse=True)
    normalized.sort(key=lambda item: -int(item.get("relevance_score", 0)))
    normalized.sort(key=lambda item: MATCH_ORDER.get(str(item.get("match_level")), 3))
    return normalized


def level_counts(papers: list[dict[str, Any]]) -> str:
    counts = Counter(paper.get("match_level", "") for paper in papers)
    return ", ".join(
        f"{level}: {counts.get(level, 0)}"
        for level in ["Strong Match", "Possible Match", "Weak Match"]
    )


def _paper_payload(raw_payload: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if isinstance(raw_payload, dict) and "papers" in raw_payload:
        papers = raw_payload["papers"]
        meta = {key: value for key, value in raw_payload.items() if key != "papers"}
    else:
        papers = raw_payload
        meta = {}
    if not isinstance(papers, list):
        raise ValueError("Input papers JSON must be a list or an object with a papers list")
    return meta, dedupe_papers(paper for paper in papers if isinstance(paper, dict))


def _chunks(papers: list[dict[str, Any]], size: int) -> list[list[dict[str, Any]]]:
    return [papers[index : index + size] for index in range(0, len(papers), size)]


def _dedupe_by_eprint_id(papers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return dedupe_papers(paper for paper in papers if str(paper.get("eprint_id", "")).strip())


def _paper_ids(papers: list[dict[str, Any]]) -> list[str]:
    return [
        str(paper.get("eprint_id", "")).strip()
        for paper in papers
        if str(paper.get("eprint_id", "")).strip()
    ]


def _merge_unique_by_eprint_id(existing: list[dict[str, Any]], updates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return merge_unique_papers(existing, updates)


def _review_status_keys(output_path: Path) -> set[str]:
    if output_path == REVIEW_CANDIDATES:
        selected_path = SELECTED
        archived_path = ARCHIVED
    else:
        selected_path = output_path.parent / "selected.json"
        archived_path = output_path.parent / "archived.json"
    return paper_key_set(
        [
            *papers_from_payload(read_json(selected_path, default={"papers": []})),
            *papers_from_payload(read_json(archived_path, default={"papers": []})),
        ]
    )


def load_ai_screened_ids(
    interest_direction: str | None = None,
    path: Path = AI_SCREENING_STATE,
) -> set[str]:
    payload = read_json(path, default={})
    if not isinstance(payload, dict):
        return set()
    saved_interest = str(payload.get("interest_direction", "") or "").strip()
    active_interest = str(interest_direction or "").strip()
    if saved_interest and saved_interest != active_interest:
        return set()
    raw_ids = payload.get("screened_ids", [])
    if not isinstance(raw_ids, list):
        return set()
    return {str(eprint_id).strip() for eprint_id in raw_ids if str(eprint_id).strip()}


def record_ai_screening(
    raw_papers: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    interest_direction: str | None = None,
    path: Path = AI_SCREENING_STATE,
) -> None:
    active_interest = str(interest_direction or "").strip()
    payload = read_json(path, default={})
    if not isinstance(payload, dict) or str(payload.get("interest_direction", "") or "").strip() != active_interest:
        payload = {"interest_direction": active_interest, "screened_ids": [], "papers": {}}

    screened_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    existing_ids = {
        str(eprint_id).strip()
        for eprint_id in payload.get("screened_ids", [])
        if str(eprint_id).strip()
    }
    candidate_ids = set(_paper_ids(candidates))
    papers_meta = payload.get("papers", {})
    if not isinstance(papers_meta, dict):
        papers_meta = {}

    for paper in raw_papers:
        eprint_id = str(paper.get("eprint_id", "")).strip()
        if not eprint_id:
            continue
        existing_ids.add(eprint_id)
        papers_meta[eprint_id] = {
            "screened_at": screened_at,
            "kept": eprint_id in candidate_ids,
            "updated": str(paper.get("updated", "") or ""),
            "title": str(paper.get("title", "") or ""),
        }

    write_json(
        path,
        {
            "interest_direction": active_interest,
            "updated_at": screened_at,
            "count": len(existing_ids),
            "screened_ids": sorted(existing_ids),
            "papers": papers_meta,
        },
    )


def _truncate_text(value: object, max_chars: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def _paper_direction(value: object, tags: list[str]) -> str:
    direction = re.sub(r"\s+", " ", str(value or "")).strip()
    if direction:
        return _truncate_text(direction, 24)
    for tag in tags:
        if tag != "ePrint":
            return _truncate_text(tag, 24)
    return "待判断"


def _compact_paper(paper: dict[str, Any], abstract_max_chars: int) -> dict[str, Any]:
    compact = {
        field: paper.get(field, "")
        for field in AI_INPUT_FIELDS
        if paper.get(field, "") not in ("", [], None)
    }
    if "abstract" in compact:
        compact["abstract"] = _truncate_text(compact["abstract"], abstract_max_chars)
    return compact


def _merge_with_original(candidate: dict[str, Any], raw_by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    eprint_id = str(candidate.get("eprint_id", "")).strip()
    original = raw_by_id.get(eprint_id, {})
    merged = {**original, **candidate}
    for field in AI_INPUT_FIELDS:
        if field in original:
            merged[field] = original[field]
    for link_field in ("paper_url", "pdf_url", "source"):
        if link_field in original:
            merged[link_field] = original[link_field]
    return merged


def _rank_sort_key(item: dict[str, Any]) -> tuple[int, int, str]:
    return (
        MATCH_ORDER.get(str(item.get("match_level", "")), 3),
        -int(item.get("relevance_score", 0) or 0),
        str(item.get("updated", "")),
    )


def _prefilter_keyword_hits(text: str, keywords: list[str]) -> list[str]:
    lower = text.lower()
    hits: list[str] = []
    for keyword in keywords:
        escaped = re.escape(keyword).replace(r"\ ", r"\s+")
        pattern = rf"(?<![a-z0-9]){escaped}(?![a-z0-9])"
        if re.search(pattern, lower) and keyword not in hits:
            hits.append(keyword)
    return hits


def _rank_with_prefilter_keywords(paper: dict[str, Any], keywords: list[str]) -> dict[str, Any]:
    haystack = " ".join([paper.get("title", ""), paper.get("abstract", ""), paper.get("category", "")])
    hits = _prefilter_keyword_hits(haystack, keywords)
    if not hits:
        ranked = heuristic_rank(paper).as_dict()
        ranked["relevance_score"] = 0
        ranked["reason"] = "未命中已保存的本地预筛关键词。"
        return ranked

    level = "Strong Match" if len(hits) >= 2 else "Possible Match"
    score = min(100, 58 + len(hits) * 8)
    tags = ["ePrint"] + [hit.upper() if len(hit) <= 5 else hit.title() for hit in hits[:9]]
    return {
        **paper,
        "paper_direction": tags[1] if len(tags) > 1 else "待判断",
        "chinese_summary": _truncate_text(paper.get("abstract", ""), 100),
        "match_level": level,
        "relevance_score": score,
        "tags": tags,
        "reason": "命中本地预筛关键词：" + "、".join(hits[:8]),
        "selected": False,
        "note": "",
    }


def plan_ai_screening(
    raw_payload: Any,
    settings: AppSettings,
    prefilter_keywords: list[str] | None = None,
) -> AiScreeningPlan:
    _, raw_papers = _paper_payload(raw_payload)

    # Prefilter is always enabled — no full scan support
    if prefilter_keywords:
        ranked = [
            _rank_with_prefilter_keywords(paper, prefilter_keywords)
            for paper in raw_papers
        ]
    else:
        ranked = [
            {**paper, **heuristic_rank(paper).as_dict()}
            for paper in raw_papers
        ]
    candidates = [paper for paper in ranked if int(paper.get("relevance_score", 0) or 0) > 0]
    candidates.sort(key=lambda item: str(item.get("updated", "")), reverse=True)
    candidates.sort(key=lambda item: -int(item.get("relevance_score", 0) or 0))
    candidates.sort(key=lambda item: MATCH_ORDER.get(str(item.get("match_level", "")), 3))
    prefilter_count = len(candidates)
    selected = candidates

    batch_count = len(_chunks(selected, settings.ai_batch_size))
    return AiScreeningPlan(
        raw_count=len(raw_papers),
        prefilter_count=prefilter_count,
        ai_count=len(selected),
        batch_count=batch_count,
        prefilter_enabled=True,
        full_scan=False,
        max_papers=len(selected),
        papers=selected,
    )


def rank_papers_with_ai(
    input_path: Path = RAW_PAPERS,
    output_path: Path = REVIEW_CANDIDATES,
    interest_direction: str | None = None,
    settings: AppSettings | None = None,
    prefilter_keywords: list[str] | None | object = _PREFILTER_KEYWORDS_UNSET,
    progress_callback: Callable[[float, int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    screening_state_path: Path | None = None,
) -> list[dict[str, Any]]:
    input_path = Path(input_path)
    output_path = Path(output_path)
    raw_payload = read_json(input_path)
    app_settings = settings or load_settings()
    prompt = build_ai_ranking_prompt(interest_direction)
    raw_meta, raw_papers = _paper_payload(raw_payload)
    state_path = screening_state_path or (
        AI_SCREENING_STATE if input_path == RAW_PAPERS else input_path.parent / "ai_screening_state.json"
    )
    screened_ids = load_ai_screened_ids(interest_direction=interest_direction, path=state_path)
    unscreened_raw_papers = [
        paper
        for paper in raw_papers
        if str(paper.get("eprint_id", "")).strip() not in screened_ids
    ]
    raw_by_id = {str(paper.get("eprint_id", "")).strip(): paper for paper in raw_papers}
    active_prefilter_keywords = (
        load_prefilter_keywords(interest_direction=interest_direction)
        if prefilter_keywords is _PREFILTER_KEYWORDS_UNSET
        else prefilter_keywords
    )
    screening_payload = {
        **raw_meta,
        "count": len(unscreened_raw_papers),
        "skipped_already_screened": len(raw_papers) - len(unscreened_raw_papers),
        "papers": unscreened_raw_papers,
    }
    screening_plan = plan_ai_screening(screening_payload, app_settings, active_prefilter_keywords)
    batches = _chunks(screening_plan.papers, app_settings.ai_batch_size)
    candidates: list[dict[str, Any]] = []

    for index, batch in enumerate(batches, start=1):
        if cancel_check and cancel_check():
            raise RuntimeError("AI screening cancelled by user")
        batch_payload = {
            **raw_meta,
            "count": len(batch),
            "papers": [
                _compact_paper(paper, app_settings.ai_abstract_max_chars)
                for paper in batch
            ],
        }
        if progress_callback:
            percent = int(((index - 0.5) / len(batches)) * 100) if batches else 100
            progress_callback(index - 0.5, len(batches), len(candidates), f"AI 筛选中 {percent}%")
        content = _call_chat_completion(app_settings, prompt, batch_payload)
        ai_payload = parse_ai_json_response(content)
        candidates.extend(_normalize_candidates(batch_payload, ai_payload))
        if progress_callback:
            percent = int((index / len(batches)) * 100) if batches else 100
            progress_callback(index, len(batches), len(candidates), f"AI 筛选中 {percent}%")

    candidates = _dedupe_by_eprint_id(candidates)
    candidates = [
        _merge_with_original(candidate, raw_by_id)
        for candidate in candidates
    ]
    candidates.sort(key=lambda item: str(item.get("updated", "")), reverse=True)
    candidates.sort(key=lambda item: -int(item.get("relevance_score", 0)))
    candidates.sort(key=lambda item: MATCH_ORDER.get(str(item.get("match_level")), 3))
    existing_candidates = _paper_payload(read_json(output_path, default={"papers": []}))[1]
    merged_candidates = _merge_unique_by_eprint_id(existing_candidates, candidates)
    assigned_elsewhere = _review_status_keys(output_path)
    merged_candidates = [
        paper for paper in merged_candidates if paper_key(paper) not in assigned_elsewhere
    ]
    merged_candidates.sort(key=lambda item: str(item.get("updated", "")), reverse=True)
    merged_candidates.sort(key=lambda item: -int(item.get("relevance_score", 0) or 0))
    merged_candidates.sort(key=lambda item: MATCH_ORDER.get(str(item.get("match_level")), 3))
    write_json(output_path, {"count": len(merged_candidates), "papers": merged_candidates})
    record_ai_screening(
        unscreened_raw_papers,
        candidates,
        interest_direction=interest_direction,
        path=state_path,
    )
    return candidates
