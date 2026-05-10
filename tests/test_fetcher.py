import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from eprint_flow.fetcher import fetch_recent_papers, parse_days_page
from eprint_flow.jsonio import read_json, write_json


def _paper_html(eprint_id: str, title: str, updated: str = "2026-05-09") -> str:
    return f"""
      <div class="d-flex mb-1">
        <div class="flex-grow-1"><a href="/{eprint_id}">{eprint_id}</a><a href="/{eprint_id}.pdf">(PDF)</a></div>
        <div><small>Last updated:&nbsp; {updated}</small></div>
      </div>
      <div class="ms-3 ms-md-5 mb-3">
        <div class="papertitle">{title}</div>
        <div class="summaryauthors">Ada Lovelace</div>
        <small class="badge category category-PKC">Public-key cryptography</small>
        <div class="paper-abstract">We study LWE.</div>
      </div>
    """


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

    def test_fetch_records_history_and_keeps_only_new_raw_papers(self):
        class FakeResponse:
            text = (
                '<div class="paperList">'
                + _paper_html("2026/1", "Known Paper")
                + _paper_html("2026/2", "New Paper")
                + "</div>"
            )

            def raise_for_status(self):
                return None

        class FakeSession:
            def get(self, url, timeout):
                return FakeResponse()

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_path = root / "raw.json"
            library_path = root / "library.json"
            history_path = root / "history.json"
            write_json(
                library_path,
                {
                    "count": 1,
                    "papers": [{"eprint_id": "2026/1", "title": "Known Paper"}],
                },
            )
            write_json(
                history_path,
                {
                    "count": 1,
                    "fetches": [{"fetched_at": "2026-05-09T12:00:00+00:00"}],
                },
            )

            with patch("eprint_flow.fetcher.requests.Session", return_value=FakeSession()), patch(
                "eprint_flow.fetcher._utc_now",
                return_value=datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc),
            ):
                new_papers = fetch_recent_papers(raw_path, library_path, history_path)

            self.assertEqual([paper["eprint_id"] for paper in new_papers], ["2026/2"])
            self.assertEqual([paper["eprint_id"] for paper in read_json(raw_path)["papers"]], ["2026/2"])
            self.assertEqual(
                [paper["eprint_id"] for paper in read_json(library_path)["papers"]],
                ["2026/1", "2026/2"],
            )
            self.assertEqual(read_json(raw_path)["mode"], "incremental")
            self.assertEqual(read_json(raw_path)["new_count"], 1)
            self.assertEqual(read_json(library_path)["count"], 2)
            self.assertEqual(read_json(root / "paper_dedupe_index.json")["count"], 2)
            latest_fetch = read_json(history_path)["fetches"][-1]
            self.assertEqual(latest_fetch["new_paper_ids"], ["2026/2"])
            self.assertEqual(latest_fetch["duplicate_count"], 1)

    def test_fetch_keeps_raw_when_new_paper_is_added_to_all_fetched(self):
        class FakeResponse:
            text = '<div class="paperList">' + _paper_html("2026/7", "Fresh Paper") + "</div>"

            def raise_for_status(self):
                return None

        class FakeSession:
            def get(self, url, timeout):
                return FakeResponse()

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_path = root / "raw.json"
            library_path = root / "library.json"
            history_path = root / "history.json"

            with patch("eprint_flow.fetcher.requests.Session", return_value=FakeSession()), patch(
                "eprint_flow.fetcher._utc_now",
                return_value=datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc),
            ):
                new_papers = fetch_recent_papers(raw_path, library_path, history_path)

            self.assertEqual([paper["eprint_id"] for paper in new_papers], ["2026/7"])
            self.assertEqual([paper["eprint_id"] for paper in read_json(raw_path)["papers"]], ["2026/7"])
            self.assertEqual([paper["eprint_id"] for paper in read_json(library_path)["papers"]], ["2026/7"])

    def test_fetch_dedupes_existing_raw_and_source_duplicates(self):
        class FakeResponse:
            text = (
                '<div class="paperList">'
                + _paper_html("2026/8", "Fresh Paper")
                + _paper_html("2026/8", "Fresh Paper Updated")
                + "</div>"
            )

            def raise_for_status(self):
                return None

        class FakeSession:
            def get(self, url, timeout):
                return FakeResponse()

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_path = root / "raw.json"
            library_path = root / "library.json"
            history_path = root / "history.json"
            write_json(raw_path, {"count": 1, "papers": [{"eprint_id": "2026/8", "title": "Old Raw"}]})

            with patch("eprint_flow.fetcher.requests.Session", return_value=FakeSession()), patch(
                "eprint_flow.fetcher._utc_now",
                return_value=datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc),
            ):
                fetch_recent_papers(raw_path, library_path, history_path)

            self.assertEqual([paper["eprint_id"] for paper in read_json(raw_path)["papers"]], ["2026/8"])
            self.assertEqual(read_json(raw_path)["papers"][0]["title"], "Fresh Paper Updated")
            self.assertEqual(read_json(library_path)["count"], 1)


if __name__ == "__main__":
    unittest.main()
