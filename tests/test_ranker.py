import unittest

from eprint_flow.ranker import heuristic_rank


class RankerTests(unittest.TestCase):
    def test_sis_keyword_does_not_match_analysis(self):
        paper = {
            "eprint_id": "2026/1",
            "title": "A Security Analysis of Protocols",
            "abstract": "This paper gives an analysis of a generic protocol.",
            "category": "Cryptographic protocols",
        }
        ranked = heuristic_rank(paper).as_dict()
        self.assertNotIn("SIS", ranked["tags"])
        self.assertEqual(ranked["relevance_score"], 0)

    def test_lattice_and_fhe_are_strong_match(self):
        paper = {
            "eprint_id": "2026/2",
            "title": "Bootstrapping for Lattice-Based FHE",
            "abstract": "We improve fully homomorphic encryption from LWE assumptions.",
            "category": "Public-key cryptography",
        }
        ranked = heuristic_rank(paper).as_dict()
        self.assertEqual(ranked["match_level"], "Strong Match")
        self.assertIn("Lattice", ranked["tags"])
        self.assertIn("FHE", ranked["tags"])


if __name__ == "__main__":
    unittest.main()
