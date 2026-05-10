import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from eprint_flow.ai_ranker import (
    build_ai_ranking_prompt,
    normalize_prefilter_keywords,
    parse_ai_json_response,
    plan_ai_screening,
    rank_papers_with_ai,
    save_prefilter_keywords,
    load_prefilter_keywords,
)
from eprint_flow.config import AI_MODEL_OPTIONS, AppSettings, DEFAULT_AI_MODEL, normalize_ai_model
from eprint_flow.jsonio import read_json, write_json


class AiRankerTests(unittest.TestCase):
    def test_prompt_keeps_interest_direction_separate(self):
        prompt = build_ai_ranking_prompt("只关注 lattice KEM 和 FHE")
        self.assertIn("感兴趣方向：", prompt)
        self.assertIn("只关注 lattice KEM 和 FHE", prompt)
        self.assertIn("规则：", prompt)
        self.assertIn("JSON 形状：", prompt)
        self.assertNotIn("返回前自检", prompt)

    def test_parse_json_response_accepts_fenced_json(self):
        payload = parse_ai_json_response('```json\n{"count": 0, "papers": []}\n```')
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["papers"], [])

    def test_default_model_is_deepseek_v4_flash(self):
        self.assertEqual(DEFAULT_AI_MODEL, "deepseek-v4-flash")

    def test_flash_model_is_supported(self):
        self.assertIn("deepseek-v4-flash", AI_MODEL_OPTIONS)
        self.assertEqual(normalize_ai_model("deepseek-v4-flash"), "deepseek-v4-flash")
        self.assertEqual(normalize_ai_model("DeepSeek-V4-Flash"), "deepseek-v4-flash")

    def test_rank_papers_with_ai_batches_requests(self):
        with TemporaryDirectory() as tmp:
            input_path = Path(tmp) / "raw.json"
            output_path = Path(tmp) / "candidates.json"
            papers = [
                {
                    "eprint_id": f"2026/{index}",
                    "title": f"Paper {index}",
                    "abstract": "Lattice KEM",
                    "updated": "2026-05-09",
                }
                for index in range(25)
            ]
            write_json(input_path, {"count": len(papers), "papers": papers})

            calls = []

            def fake_call(settings, prompt, raw_payload, use_response_format=True):
                calls.append(raw_payload["count"])
                return '{"count": 1, "papers": [{"eprint_id": "' + raw_payload["papers"][0]["eprint_id"] + '", "chinese_summary": "相关", "match_level": "Strong Match", "relevance_score": 90, "tags": ["ePrint", "Lattice"], "reason": "命中 lattice", "selected": false, "note": ""}]}'

            settings = AppSettings(ai_api_key="key", ai_batch_size=10, ai_timeout_seconds=60)
            with patch("eprint_flow.ai_ranker._call_chat_completion", side_effect=fake_call):
                progress = []
                ranked = rank_papers_with_ai(
                    input_path,
                    output_path,
                    settings=settings,
                    prefilter_keywords=None,
                    progress_callback=lambda done, total, kept, message: progress.append((done, total, kept, message)),
                )

            self.assertEqual(calls, [10, 10, 5])
            self.assertGreater(progress[0][0], 0)
            self.assertLess(progress[0][0], 1)
            self.assertIn("AI 筛选中", progress[0][3])
            self.assertIn("%", progress[0][3])
            self.assertEqual(len(ranked), 3)
            self.assertEqual(read_json(output_path)["count"], 3)

    def test_rank_papers_skips_already_screened_for_same_interest(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            input_path = root / "raw.json"
            output_path = root / "candidates.json"
            state_path = root / "ai_screening_state.json"
            write_json(
                input_path,
                {
                    "count": 2,
                    "papers": [
                        {"eprint_id": "2026/1", "title": "Old Lattice", "abstract": "LWE", "updated": "2026-05-09"},
                        {"eprint_id": "2026/2", "title": "New Lattice", "abstract": "LWE", "updated": "2026-05-10"},
                    ],
                },
            )
            write_json(
                state_path,
                {
                    "interest_direction": "lattice",
                    "screened_ids": ["2026/1"],
                    "papers": {},
                },
            )
            calls = []

            def fake_call(settings, prompt, raw_payload, use_response_format=True):
                calls.append([paper["eprint_id"] for paper in raw_payload["papers"]])
                return '{"count": 1, "papers": [{"eprint_id": "2026/2", "chinese_summary": "相关", "match_level": "Strong Match", "relevance_score": 90, "tags": ["ePrint", "Lattice"], "reason": "命中 lattice", "selected": false, "note": ""}]}'

            settings = AppSettings(ai_api_key="key", ai_batch_size=10)
            with patch("eprint_flow.ai_ranker._call_chat_completion", side_effect=fake_call):
                ranked = rank_papers_with_ai(
                    input_path,
                    output_path,
                    interest_direction="lattice",
                    settings=settings,
                    prefilter_keywords=None,
                    screening_state_path=state_path,
                )

            self.assertEqual(calls, [["2026/2"]])
            self.assertEqual([paper["eprint_id"] for paper in ranked], ["2026/2"])
            self.assertEqual(read_json(state_path)["screened_ids"], ["2026/1", "2026/2"])

    def test_rank_papers_excludes_selected_and_archived_from_candidates(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            input_path = root / "raw.json"
            output_path = root / "review_candidates.json"
            write_json(
                input_path,
                {
                    "count": 3,
                    "papers": [
                        {"eprint_id": "2026/1", "title": "Selected Lattice", "abstract": "LWE", "updated": "2026-05-09"},
                        {"eprint_id": "2026/2", "title": "Archived Lattice", "abstract": "LWE", "updated": "2026-05-09"},
                        {"eprint_id": "2026/3", "title": "Fresh Lattice", "abstract": "LWE", "updated": "2026-05-09"},
                    ],
                },
            )
            write_json(root / "selected.json", {"count": 1, "papers": [{"eprint_id": "2026/1"}]})
            write_json(root / "archived.json", {"count": 1, "papers": [{"eprint_id": "2026/2"}]})

            def fake_call(settings, prompt, raw_payload, use_response_format=True):
                papers = [
                    {
                        "eprint_id": paper["eprint_id"],
                        "chinese_summary": "相关",
                        "match_level": "Strong Match",
                        "relevance_score": 90,
                        "tags": ["ePrint", "Lattice"],
                        "reason": "命中 lattice",
                        "selected": False,
                        "note": "",
                    }
                    for paper in raw_payload["papers"]
                ]
                return '{"count": 3, "papers": ' + __import__("json").dumps(papers) + "}"

            settings = AppSettings(ai_api_key="key", ai_batch_size=10)
            with patch("eprint_flow.ai_ranker._call_chat_completion", side_effect=fake_call):
                ranked = rank_papers_with_ai(input_path, output_path, settings=settings, prefilter_keywords=None)

            self.assertEqual([paper["eprint_id"] for paper in ranked], ["2026/1", "2026/2", "2026/3"])
            self.assertEqual([paper["eprint_id"] for paper in read_json(output_path)["papers"]], ["2026/3"])

    def test_prefilter_sends_all_candidates_to_ai(self):
        raw_payload = {
            "count": 4,
            "papers": [
                {"eprint_id": "2026/1", "title": "Lattice FHE", "abstract": "LWE and FHE", "updated": "2026-05-04"},
                {"eprint_id": "2026/2", "title": "Kyber KEM", "abstract": "post-quantum kem", "updated": "2026-05-03"},
                {"eprint_id": "2026/3", "title": "Generic Protocol", "abstract": "a generic protocol", "updated": "2026-05-02"},
                {"eprint_id": "2026/4", "title": "Polynomial Ring", "abstract": "ring sampler", "updated": "2026-05-01"},
            ],
        }
        settings = AppSettings(ai_api_key="key", ai_batch_size=10, ai_prefilter_enabled=True)
        plan = plan_ai_screening(raw_payload, settings)
        self.assertEqual(plan.raw_count, 4)
        self.assertGreaterEqual(plan.prefilter_count, 3)
        # All prefilter-matched candidates go to AI (no max limit)
        self.assertEqual(plan.ai_count, plan.prefilter_count)
        self.assertTrue(plan.prefilter_enabled)
        self.assertFalse(plan.full_scan)

    def test_prefilter_always_enabled_no_full_scan(self):
        raw_payload = {
            "count": 2,
            "papers": [
                {"eprint_id": "2026/1", "title": "Lattice FHE", "abstract": "LWE", "updated": "2026-05-04"},
                {"eprint_id": "2026/2", "title": "Generic Protocol", "abstract": "a generic protocol", "updated": "2026-05-03"},
            ],
        }
        settings = AppSettings(ai_api_key="key", ai_batch_size=10, ai_prefilter_enabled=False)
        plan = plan_ai_screening(raw_payload, settings)
        self.assertFalse(plan.full_scan)
        self.assertTrue(plan.prefilter_enabled)
        # Only the LWE paper matches, not the generic protocol
        self.assertEqual(plan.ai_count, 1)

    def test_ai_payload_truncates_abstract_and_merges_original_fields(self):
        with TemporaryDirectory() as tmp:
            input_path = Path(tmp) / "raw.json"
            output_path = Path(tmp) / "candidates.json"
            long_abstract = "Lattice " + ("detail " * 50)
            write_json(
                input_path,
                {
                    "count": 1,
                    "papers": [
                        {
                            "eprint_id": "2026/1",
                            "title": "Lattice KEM",
                            "abstract": long_abstract,
                            "updated": "2026-05-09",
                            "paper_url": "https://eprint.iacr.org/2026/1",
                            "pdf_url": "https://eprint.iacr.org/2026/1.pdf",
                            "source": "local-test",
                        }
                    ],
                },
            )

            def fake_call(settings, prompt, raw_payload, use_response_format=True):
                paper = raw_payload["papers"][0]
                self.assertLessEqual(len(paper["abstract"]), settings.ai_abstract_max_chars)
                self.assertNotIn("paper_url", paper)
                self.assertNotIn("pdf_url", paper)
                self.assertNotIn("source", paper)
                return '{"count": 1, "papers": [{"eprint_id": "2026/1", "chinese_summary": "相关", "match_level": "Strong Match", "relevance_score": 90, "tags": ["ePrint", "Lattice"], "reason": "命中 lattice", "selected": false, "note": ""}]}'

            settings = AppSettings(ai_api_key="key", ai_batch_size=10, ai_abstract_max_chars=40)
            with patch("eprint_flow.ai_ranker._call_chat_completion", side_effect=fake_call):
                ranked = rank_papers_with_ai(input_path, output_path, settings=settings, prefilter_keywords=None)

            self.assertEqual(ranked[0]["abstract"], long_abstract)
            self.assertEqual(ranked[0]["pdf_url"], "https://eprint.iacr.org/2026/1.pdf")
            self.assertEqual(ranked[0]["chinese_summary"], "相关")

    def test_normalize_prefilter_keywords_accepts_strings_and_dicts(self):
        keywords = normalize_prefilter_keywords(
            {"keywords": [" LWE ", {"keyword": "FHE"}, {"term": "lattice"}, "lwe"]}
        )
        self.assertEqual(keywords, ["lwe", "fhe", "lattice"])

    def test_load_prefilter_keywords_requires_matching_interest(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "keywords.json"
            save_prefilter_keywords(["lwe", "fhe"], "lattice", path)
            self.assertEqual(load_prefilter_keywords(path, "lattice"), ["lwe", "fhe"])
            self.assertIsNone(load_prefilter_keywords(path, "zero knowledge"))

    def test_saved_prefilter_keywords_drive_local_prefilter(self):
        raw_payload = {
            "count": 2,
            "papers": [
                {"eprint_id": "2026/1", "title": "Vector commitment", "abstract": "zero knowledge proof", "updated": "2026-05-04"},
                {"eprint_id": "2026/2", "title": "Lattice FHE", "abstract": "LWE", "updated": "2026-05-03"},
            ],
        }
        settings = AppSettings(ai_api_key="key", ai_batch_size=10)
        plan = plan_ai_screening(raw_payload, settings, prefilter_keywords=["zero knowledge"])
        self.assertEqual(plan.ai_count, 1)
        self.assertEqual(plan.papers[0]["eprint_id"], "2026/1")


if __name__ == "__main__":
    unittest.main()
