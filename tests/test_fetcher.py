import unittest

from eprint_flow.fetcher import parse_days_page


class FetcherTests(unittest.TestCase):
    def test_parse_days_page_extracts_core_fields(self):
        html = """
        <div class="paperList">
          <div class="d-flex mb-1">
            <div class="flex-grow-1"><a href="/2026/123">2026/123</a><a href="/2026/123.pdf">(PDF)</a></div>
            <div><small>Last updated:&nbsp; 2026-05-09</small></div>
          </div>
          <div class="ms-3 ms-md-5 mb-3">
            <div class="papertitle">A Lattice KEM</div>
            <div class="summaryauthors">Ada Lovelace and Alan Turing</div>
            <small class="badge category category-PKC">Public-key cryptography</small>
            <div id="abstract-2026-123" class="paper-abstract">We study LWE.</div>
          </div>
        </div>
        """
        papers = parse_days_page(html)
        self.assertEqual(len(papers), 1)
        paper = papers[0]
        self.assertEqual(paper["eprint_id"], "2026/123")
        self.assertEqual(paper["title"], "A Lattice KEM")
        self.assertEqual(paper["authors"], ["Ada Lovelace", "Alan Turing"])
        self.assertEqual(paper["updated"], "2026-05-09")
        self.assertEqual(paper["pdf_url"], "https://eprint.iacr.org/2026/123.pdf")


if __name__ == "__main__":
    unittest.main()

