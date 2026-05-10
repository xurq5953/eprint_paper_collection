from __future__ import annotations

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOCAL_DIR = PROJECT_ROOT / "local"
DATA_DIR = LOCAL_DIR / "data"
LOGS_DIR = LOCAL_DIR / "logs"
RAW_PAPERS = DATA_DIR / "papers_raw.json"
FETCHED_PAPERS = DATA_DIR / "papers_fetched.json"
FETCH_HISTORY = DATA_DIR / "fetch_history.json"
REVIEW_CANDIDATES = DATA_DIR / "review_candidates.json"
SELECTED = DATA_DIR / "selected.json"
ARCHIVED = DATA_DIR / "archived.json"
REVIEW_STATE = DATA_DIR / "review_state.json"
AI_SCREENING_STATE = DATA_DIR / "ai_screening_state.json"
AI_PROMPT = DATA_DIR / "ai_rank_prompt.md"
INTEREST_DIRECTION = DATA_DIR / "interest_direction.md"
PREFILTER_KEYWORDS = DATA_DIR / "prefilter_keywords.json"
PAPER_DEDUPE_INDEX = DATA_DIR / "paper_dedupe_index.json"
DEFAULT_INTEREST_DIRECTION = "示例方向：后量子密码、全同态加密、零知识证明。"

DEFAULT_VAULT = Path.home() / "Documents" / "Obsidian Vault"


def ensure_local_state() -> None:
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if not INTEREST_DIRECTION.exists():
        INTEREST_DIRECTION.write_text(DEFAULT_INTEREST_DIRECTION + "\n", encoding="utf-8")
