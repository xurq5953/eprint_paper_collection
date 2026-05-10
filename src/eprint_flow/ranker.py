from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .jsonio import read_json, write_json
from .paper_dedupe import dedupe_papers
from .paths import DEFAULT_INTEREST_DIRECTION, RAW_PAPERS, REVIEW_CANDIDATES


INTEREST_PROFILE = DEFAULT_INTEREST_DIRECTION


STRONG_KEYWORDS = {
    "lattice": "Lattice",
    "lwe": "LWE/RLWE",
    "rlwe": "LWE/RLWE",
    "module-lwe": "Module-LWE",
    "sis": "SIS",
    "mlwe": "Module-LWE",
    "ring-lwe": "Ring-LWE",
    "homomorphic": "Homomorphic Encryption",
    "fhe": "FHE",
    "fully homomorphic": "FHE",
    "bootstrapping": "FHE bootstrapping",
    "ckks": "CKKS",
    "bfv": "BFV/BGV",
    "bgv": "BFV/BGV",
    "tfhe": "TFHE",
    "post-quantum": "PQC",
    "post quantum": "PQC",
    "pqc": "PQC",
    "kyber": "ML-KEM/Kyber",
    "dilithium": "ML-DSA/Dilithium",
    "falcon": "Falcon",
    "kem": "KEM",
    "side-channel": "Side Channel",
    "constant-time": "Constant-Time",
    "masked": "Masking",
}

POSSIBLE_KEYWORDS = {
    "polynomial ring": "Polynomial Ring",
    "isogeny": "PQC-adjacent",
    "hash-based": "Hash-Based Signature",
    "code-based": "Code-Based Cryptography",
    "multivariate": "Multivariate Cryptography",
    "threshold kem": "Threshold KEM",
    "threshold signature": "Threshold Signature",
    "parameter selection": "Parameter Selection",
}

WEAK_KEYWORDS = {
    "polynomial commitment": "Polynomial Commitment",
    "module": "Module",
    "ring": "Ring",
    "ntt": "NTT",
    "sampler": "Sampler",
    "rejection sampling": "Rejection Sampling",
    "decryption failure": "Decryption Failure",
}


@dataclass
class RankedPaper:
    paper: dict[str, Any]
    paper_direction: str
    chinese_summary: str
    match_level: str
    relevance_score: int
    tags: list[str]
    reason: str
    selected: bool = False
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        data = dict(self.paper)
        data.update(
            {
                "paper_direction": self.paper_direction,
                "chinese_summary": self.chinese_summary,
                "match_level": self.match_level,
                "relevance_score": self.relevance_score,
                "tags": self.tags,
                "reason": self.reason,
                "selected": self.selected,
                "note": self.note,
            }
        )
        return data


def _abstract_lead(text: str, max_chars: int = 180) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def _summary_lead(text: str, max_chars: int = 100) -> str:
    return _abstract_lead(text, max_chars)


def _keyword_hits(text: str, mapping: dict[str, str]) -> list[str]:
    lower = text.lower()
    tags = []
    for keyword, tag in mapping.items():
        escaped = re.escape(keyword.lower()).replace(r"\ ", r"\s+")
        pattern = rf"(?<![a-z0-9]){escaped}(?![a-z0-9])"
        if re.search(pattern, lower) and tag not in tags:
            tags.append(tag)
    return tags


def heuristic_rank(paper: dict[str, Any]) -> RankedPaper:
    haystack = " ".join([paper.get("title", ""), paper.get("abstract", ""), paper.get("category", "")])
    tags = _keyword_hits(haystack, STRONG_KEYWORDS)
    possible = _keyword_hits(haystack, POSSIBLE_KEYWORDS)
    weak = _keyword_hits(haystack, WEAK_KEYWORDS)

    all_tags = tags + [tag for tag in possible + weak if tag not in tags]
    if tags:
        level = "Strong Match"
        score = min(100, 78 + len(tags) * 4 + len(possible) * 2)
        reason = "命中直接兴趣关键词：" + "、".join(tags[:6])
    elif possible:
        level = "Possible Match"
        score = min(77, 52 + len(possible) * 5 + len(weak))
        reason = "命中相邻但具体的兴趣线索：" + "、".join(possible[:6])
    elif weak:
        level = "Weak Match"
        score = min(51, 30 + len(weak) * 4)
        reason = "仅有弱相关技术线索，建议快速人工判断：" + "、".join(weak[:6])
    else:
        level = "Weak Match"
        score = 0
        reason = "未命中用户兴趣方向的具体关键词。"

    if not all_tags:
        all_tags = ["ePrint"]
    elif "ePrint" not in all_tags:
        all_tags.insert(0, "ePrint")

    return RankedPaper(
        paper=paper,
        paper_direction=next((tag for tag in all_tags if tag != "ePrint"), "待判断"),
        chinese_summary=_summary_lead(paper.get("abstract", "")),
        match_level=level,
        relevance_score=score,
        tags=all_tags[:10],
        reason=reason,
    )


def rank_papers(
    input_path=RAW_PAPERS,
    output_path=REVIEW_CANDIDATES,
    batch_size: int = 20,
) -> list[dict[str, Any]]:
    _ = batch_size
    payload = read_json(input_path)
    papers = payload["papers"] if isinstance(payload, dict) and "papers" in payload else payload

    ranked = dedupe_papers([
        ranked_paper
        for paper in papers
        if (ranked_paper := heuristic_rank(paper).as_dict()).get("relevance_score", 0) > 0
    ])
    ranked.sort(key=lambda item: item.get("updated", ""), reverse=True)
    ranked.sort(key=lambda item: -int(item.get("relevance_score", 0)))
    ranked.sort(key=lambda item: {"Strong Match": 0, "Possible Match": 1, "Weak Match": 2}.get(item["match_level"], 3))
    write_json(output_path, {"count": len(ranked), "papers": ranked})
    return ranked
