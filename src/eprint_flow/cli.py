from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from .ai_ranker import build_ai_ranking_prompt, level_counts, rank_papers_with_ai
from .fetcher import fetch_recent_papers
from .obsidian import update_obsidian
from .paths import AI_PROMPT, PROJECT_ROOT, RAW_PAPERS, REVIEW_CANDIDATES, REVIEW_STATE, SELECTED
from .ranker import rank_papers
from .zotero import import_to_zotero


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def _cmd_fetch(_: argparse.Namespace) -> int:
    papers = fetch_recent_papers()
    print(f"Fetched {len(papers)} papers into {_display_path(RAW_PAPERS)}")
    return 0


def _cmd_rank(args: argparse.Namespace) -> int:
    papers = rank_papers(batch_size=args.batch_size)
    counts = {"Strong Match": 0, "Possible Match": 0, "Weak Match": 0}
    for paper in papers:
        counts[paper["match_level"]] = counts.get(paper["match_level"], 0) + 1
    print(f"Ranked {len(papers)} papers into {_display_path(REVIEW_CANDIDATES)}")
    print("Counts:", ", ".join(f"{level}: {count}" for level, count in counts.items()))
    return 0


def _cmd_prompt(args: argparse.Namespace) -> int:
    prompt = build_ai_ranking_prompt(args.interest)
    AI_PROMPT.parent.mkdir(parents=True, exist_ok=True)
    AI_PROMPT.write_text(prompt + "\n", encoding="utf-8")
    print(f"Wrote AI prompt preview to {AI_PROMPT}")
    return 0


def _cmd_ai_rank(args: argparse.Namespace) -> int:
    papers = rank_papers_with_ai(interest_direction=args.interest)
    print(f"AI ranked {len(papers)} papers into {_display_path(REVIEW_CANDIDATES)}")
    print("Counts:", level_counts(papers))
    return 0


def _cmd_review(args: argparse.Namespace) -> int:
    app = Path(__file__).with_name("review_app.py")
    cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(app),
        "--server.port",
        str(args.port),
        "--",
        "--candidates",
        str(REVIEW_CANDIDATES),
        "--selected",
        str(SELECTED),
        "--state",
        str(REVIEW_STATE),
    ]
    print(f"Starting review UI at http://localhost:{args.port}")
    return subprocess.call(cmd)


def _cmd_import(args: argparse.Namespace) -> int:
    dry_run = not args.execute
    papers, zotero_keys = import_to_zotero(dry_run=dry_run)
    if dry_run:
        print(f"Dry run: {len(papers)} selected papers would be imported.")
        for paper in papers:
            print(f"- {paper.get('eprint_id')} {paper.get('title')} [{paper.get('match_level')}]")
        print("Run with --execute to write Zotero and Obsidian.")
        return 0

    written = update_obsidian(selected_papers=papers, zotero_keys=zotero_keys)
    print(f"Imported/updated {len(zotero_keys)} Zotero items.")
    print(f"Wrote {len(written)} Obsidian files.")
    for path in written[-3:]:
        print(f"- {path}")
    return 0


def _cmd_obsidian(args: argparse.Namespace) -> int:
    written = update_obsidian()
    print(f"Wrote {len(written)} Obsidian files.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="eprint-flow")
    sub = parser.add_subparsers(dest="command", required=True)

    fetch = sub.add_parser("fetch", help="Fetch ePrint papers updated in the last 31 days.")
    fetch.set_defaults(func=_cmd_fetch)

    rank = sub.add_parser("rank", help="Create a local keyword baseline ranking.")
    rank.add_argument("--batch-size", type=int, default=20)
    rank.set_defaults(func=_cmd_rank)

    prompt = sub.add_parser("prompt", help="Write the AI prompt preview used for API ranking.")
    prompt.add_argument("--interest", default=None, help="Free-form interest direction text.")
    prompt.set_defaults(func=_cmd_prompt)

    ai_rank = sub.add_parser("ai-rank", help="Rank papers by calling the configured AI API.")
    ai_rank.add_argument("--interest", default=None, help="Free-form interest direction text.")
    ai_rank.set_defaults(func=_cmd_ai_rank)

    review = sub.add_parser("review", help="Start the Streamlit review UI.")
    review.add_argument("--port", type=int, default=8501)
    review.set_defaults(func=_cmd_review)

    import_cmd = sub.add_parser("import", help="Import selected papers to Zotero and Obsidian.")
    import_cmd.add_argument("--execute", action="store_true", help="Actually write Zotero and Obsidian. Without this, dry-run only.")
    import_cmd.set_defaults(func=_cmd_import)

    obsidian = sub.add_parser("obsidian", help="Only update Obsidian from selected.json.")
    obsidian.set_defaults(func=_cmd_obsidian)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
