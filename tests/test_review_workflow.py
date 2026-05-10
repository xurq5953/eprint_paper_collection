import tempfile
import unittest
from pathlib import Path

from eprint_flow.jsonio import read_json, write_json
from eprint_flow.review_app import (
    _add_prefilter_keyword,
    _archive_preview_ids,
    _archive_review_rows,
    _prefilter_keywords_markup,
    _remove_prefilter_keyword,
    _save_review_rows,
)


class ReviewWorkflowTests(unittest.TestCase):
    def test_prefilter_keyword_edit_helpers_normalize_and_dedupe(self):
        keywords = ["lwe", "fhe"]

        self.assertEqual(_remove_prefilter_keyword(keywords, "lwe"), ["fhe"])
        self.assertEqual(_add_prefilter_keyword(keywords, "  Ring   LWE  "), ["lwe", "fhe", "ring lwe"])
        self.assertEqual(_add_prefilter_keyword(keywords, "FHE"), ["lwe", "fhe"])

    def test_prefilter_keyword_markup_uses_natural_width_chips(self):
        markup = _prefilter_keywords_markup(["ring lwe", "fhe"])

        self.assertIn('class="prefilter-keyword-pill"', markup)
        self.assertIn('class="prefilter-keyword-delete"', markup)
        self.assertIn("delete_prefilter_keyword=ring%20lwe", markup)
        self.assertIn('target="_self"', markup)
        self.assertIn('class="prefilter-keyword-add"', markup)
        self.assertIn("show_prefilter_keyword_add=1", markup)

    def test_save_moves_selected_papers_out_of_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidates = root / "review_candidates.json"
            selected = root / "selected.json"
            archived = root / "archived.json"
            raw = root / "papers_raw.json"
            state = root / "review_state.json"
            write_json(selected, {"count": 1, "papers": [{"eprint_id": "2026/0", "title": "Existing"}]})
            write_json(
                archived,
                {"count": 2, "papers": [{"eprint_id": "2026/1"}, {"eprint_id": "2026/2"}]},
            )
            write_json(
                raw,
                {"count": 2, "papers": [{"eprint_id": "2026/1"}, {"eprint_id": "2026/2"}]},
            )

            selected_count, remaining_count = _save_review_rows(
                [
                    {"eprint_id": "2026/1", "title": "Keep", "selected": True, "tags_text": "ePrint, Lattice"},
                    {"eprint_id": "2026/2", "title": "Review later", "selected": False, "tags_text": "ePrint"},
                ],
                candidates,
                selected,
                state,
                archived,
                raw,
            )

            self.assertEqual(selected_count, 2)
            self.assertEqual(remaining_count, 1)
            self.assertEqual(read_json(candidates)["papers"][0]["eprint_id"], "2026/2")
            self.assertEqual(read_json(state)["papers"][0]["eprint_id"], "2026/2")
            self.assertEqual(
                [paper["eprint_id"] for paper in read_json(selected)["papers"]],
                ["2026/0", "2026/1"],
            )
            self.assertEqual(read_json(archived)["papers"], [])
            self.assertEqual(read_json(raw)["papers"], [])

    def test_archive_preview_archives_to_target_and_skips_selected(self):
        visible_rows = [
            {"eprint_id": "2026/1", "selected": False},
            {"eprint_id": "2026/2", "selected": True},
            {"eprint_id": "2026/3", "selected": False},
            {"eprint_id": "2026/4", "selected": False},
        ]

        archive_ids = _archive_preview_ids(visible_rows, "2026/3")

        self.assertEqual(archive_ids, ["2026/1", "2026/3"])

    def test_archive_preview_returns_empty_for_hidden_target(self):
        visible_rows = [
            {"eprint_id": "2026/1", "selected": False},
            {"eprint_id": "2026/2", "selected": False},
        ]

        archive_ids = _archive_preview_ids(visible_rows, "2026/3")

        self.assertEqual(archive_ids, [])

    def test_archive_confirm_dedupes_archived_papers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidates = root / "review_candidates.json"
            archived = root / "archived.json"
            selected = root / "selected.json"
            raw = root / "papers_raw.json"
            state = root / "review_state.json"
            write_json(archived, {"count": 1, "papers": [{"eprint_id": "2026/1", "title": "Old"}]})
            write_json(selected, {"count": 1, "papers": [{"eprint_id": "2026/2", "title": "Selected"}]})
            write_json(raw, {"count": 2, "papers": [{"eprint_id": "2026/1"}, {"eprint_id": "2026/3"}]})

            archived_count, remaining_count = _archive_review_rows(
                [
                    {"eprint_id": "2026/1", "title": "New", "selected": False, "tags_text": "ePrint"},
                    {"eprint_id": "2026/2", "title": "Selected", "selected": True, "tags_text": "ePrint"},
                    {"eprint_id": "2026/3", "title": "Later", "selected": False, "tags_text": "ePrint"},
                ],
                ["2026/1", "2026/2"],
                candidates,
                archived,
                state,
                selected,
                raw,
            )

            self.assertEqual(archived_count, 1)
            self.assertEqual(remaining_count, 2)
            self.assertEqual(
                [paper["eprint_id"] for paper in read_json(candidates)["papers"]],
                ["2026/2", "2026/3"],
            )
            archived_payload = read_json(archived)["papers"]
            self.assertEqual(len(archived_payload), 1)
            self.assertEqual(archived_payload[0]["title"], "New")
            self.assertIn("archived_at", archived_payload[0])
            self.assertEqual([paper["eprint_id"] for paper in read_json(raw)["papers"]], [])


if __name__ == "__main__":
    unittest.main()
