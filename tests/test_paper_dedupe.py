import unittest

from eprint_flow.paper_dedupe import dedupe_papers, paper_key, reconcile_status_lists


class PaperDedupeTests(unittest.TestCase):
    def test_eprint_id_takes_priority_over_content_hash(self):
        papers = [
            {"eprint_id": "2026/1", "title": "Old"},
            {"eprint_id": "2026/1", "title": "New"},
        ]

        deduped = dedupe_papers(papers)

        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0]["title"], "New")
        self.assertTrue(paper_key(deduped[0]).startswith("id:2026/1"))

    def test_missing_eprint_id_uses_stable_content_hash(self):
        papers = [
            {"title": "A Paper", "authors": ["Ada"], "updated": "2026-05-10"},
            {"title": " A   Paper ", "authors": ["Ada"], "updated": "2026-05-10"},
        ]

        self.assertEqual(len(dedupe_papers(papers)), 1)
        self.assertTrue(paper_key(papers[0]).startswith("hash:"))

    def test_status_reconciliation_uses_selected_priority(self):
        reconciled = reconcile_status_lists(
            {
                "raw": [{"eprint_id": "2026/1"}, {"eprint_id": "2026/2"}],
                "archived": [{"eprint_id": "2026/1"}, {"eprint_id": "2026/3"}],
                "review_candidates": [{"eprint_id": "2026/3"}],
                "selected": [{"eprint_id": "2026/1"}],
            }
        )

        self.assertEqual([paper["eprint_id"] for paper in reconciled["selected"]], ["2026/1"])
        self.assertEqual([paper["eprint_id"] for paper in reconciled["review_candidates"]], ["2026/3"])
        self.assertEqual(reconciled["archived"], [])
        self.assertEqual([paper["eprint_id"] for paper in reconciled["raw"]], ["2026/2"])


if __name__ == "__main__":
    unittest.main()
