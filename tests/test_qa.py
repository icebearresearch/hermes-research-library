from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from library import Library
from pdf_qa import find_passages, pdf_pages
from test_library import PAPER


class QuestionAnswerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.library = Library(Path(self.temp.name))
        self.source = {
            "arxiv_id": "1706.03762v7", "source_type": "arxiv_pdf", "source_hash": "a" * 64,
            "source_url": "https://arxiv.org/pdf/1706.03762v7", "page_count": 3,
            "low_text_pages": [], "limitations": "Text extraction only.",
            "chunks": [[{"page": 1, "text": "Introduction. This paper investigates conversational memory and retrieval. " * 30},
                        {"page": 2, "text": "Table 2: Deep memory retrieval. GPT-4 accuracy: baseline 32.1%; "}],
                       [{"page": 2, "text": "MemGPT 92.5%. These numbers apply only to this benchmark.\nLimitations: generated questions."},
                        {"page": 3, "text": "Document question answering uses a sample of 50 NaturalQuestions questions.\nReferences."}]]}
        with closing(self.library.connect()) as db, db:
            db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)", ("1706.03762", json.dumps(PAPER), "preserve note", "2026-12-07"))
            db.execute("INSERT INTO pdf_sources VALUES (?, ?)", ("1706.03762", json.dumps(self.source)))

    def test_question_retrieves_exact_evidence_and_canonical_page_citation_offline(self):
        with patch("pdf_reader.download_pdf", side_effect=AssertionError("must stay offline")):
            result = self.library.ask_paper("https://arxiv.org/abs/1706.03762", "What is the accuracy?", "GPT-4 accuracy baseline", limit=2)
        passage = result["passages"][0]
        self.assertEqual(passage["page"], 2)
        self.assertIn("32.1%", passage["text"])
        self.assertIn("92.5%", passage["text"])
        self.assertEqual(passage["citation"], "[p. 2](https://arxiv.org/pdf/1706.03762v7#page=2)")
        self.assertEqual(result["arxiv_id"], "1706.03762v7")
        self.assertEqual(result["source_hash"], self.source["source_hash"])
        self.assertEqual(passage["text"], pdf_pages(self.source)[2][passage["start"]:passage["end"]])

    def test_no_match_is_not_fabricated_evidence_or_proof_of_absence(self):
        result = self.library.ask_paper("1706.03762", "Electricity in kilowatt-hours?", "kilowatt electricity consumption")
        self.assertFalse(result["matches_found"])
        self.assertEqual(result["passages"], [])
        self.assertIn("does NOT prove", result["guidance"])
        self.assertNotIn("answer", result)

    def test_page_read_reassembles_chunk_boundaries_and_keeps_qualifications(self):
        page = self.library.read_pdf_page("1706.03762", 2)
        self.assertIn("baseline 32.1%; MemGPT 92.5%", page["text"])
        self.assertIn("only to this benchmark", page["text"])
        self.assertTrue(page["page_text_complete"])
        self.assertIsNone(page["next_offset"])
        self.assertEqual(page["page_url"], "https://arxiv.org/pdf/1706.03762v7#page=2")

    def test_long_page_pagination_preserves_every_character(self):
        content = "Evidence about memory. " * 1400
        self.source["chunks"] = [[{"page": 1, "text": content[:15000]}], [{"page": 1, "text": content[15000:]}]]
        self.source["page_count"] = 1
        with closing(self.library.connect()) as db, db:
            db.execute("UPDATE pdf_sources SET payload=?", (json.dumps(self.source),))
        first = self.library.read_pdf_page("1706.03762", 1)
        self.assertFalse(first["page_text_complete"])
        text, page = first["text"], first
        while page["next_offset"] is not None:
            page = self.library.read_pdf_page("1706.03762", 1, page["next_offset"])
            text += page["text"]
        self.assertEqual(text, content)

    def test_qa_does_not_change_library_summary_or_full_reading_coverage(self):
        abstract = self.library.prepare_summary("1706.03762")
        self.library.save_summary("1706.03762", "Existing summary", abstract["source_hash"])
        self.library.update_tags("1706.03762", ["keep"])
        self.library.set_status("1706.03762", "reading")
        full = self.library.prepare_summary("1706.03762", "arxiv_pdf")
        before = self.library.list_saved()
        self.library.ask_paper("1706.03762", "How many questions?", "NaturalQuestions 50")
        self.library.read_pdf_page("1706.03762", 3)
        self.assertEqual(before, Library(self.library.directory).list_saved())
        with closing(self.library.connect()) as db:
            self.assertEqual(db.execute("SELECT served FROM pdf_readings WHERE read_id=?", (full["read_id"],)).fetchone()[0], "[0]")

    def test_invalid_requests_fail_before_fetch_and_unknown_pages_fail_clearly(self):
        with patch.object(self.library, "_pdf_source") as fetch:
            for args in ({"question": ""}, {"question": "x" * 2001}, {"question": "What is it?"},
                         {"question": "test", "search_query": " "}, {"question": "test", "limit": True},
                         {"question": "test", "limit": 6}):
                with self.subTest(args=str(args)[:100]), self.assertRaises(ValueError):
                    self.library.ask_paper("1706.03762", **args)
            for page, offset in [(0, 0), (True, 0), (201, 0), (1, -1), (1, True)]:
                with self.assertRaises(ValueError):
                    self.library.read_pdf_page("1706.03762", page, offset)
            fetch.assert_not_called()
        with self.assertRaisesRegex(ValueError, "3 pages"):
            self.library.read_pdf_page("1706.03762", 4)
        with self.assertRaisesRegex(ValueError, "past the page"):
            self.library.read_pdf_page("1706.03762", 2, 999999)
        with self.assertRaisesRegex(ValueError, "not in your library"):
            self.library.ask_paper("2301.00001", "memory")

    def test_low_text_warnings_are_propagated(self):
        self.source["low_text_pages"] = [2]
        with closing(self.library.connect()) as db, db:
            db.execute("UPDATE pdf_sources SET payload=?", (json.dumps(self.source),))
        result = self.library.ask_paper("1706.03762", "accuracy")
        self.assertEqual(result["low_text_pages"], [2])
        self.assertTrue(self.library.read_pdf_page("1706.03762", 2)["low_text"])

    def test_unicode_and_line_hyphenation_match_original_evidence(self):
        self.source["chunks"] = [[{"page": 1, "text": "Café memory supports search. The archi-\ntecture supports retrieval."}]]
        self.assertEqual(find_passages(self.source, "CAFÉ MEMORY", 1)[0]["page"], 1)
        self.assertIn("archi-\ntecture", find_passages(self.source, "architecture", 1)[0]["text"])

    def test_first_question_downloads_missing_pdf_without_creating_full_reading(self):
        from test_pdf import sample_pdf
        with closing(self.library.connect()) as db, db:
            db.execute("DELETE FROM pdf_sources")
        with patch("pdf_reader.download_pdf", return_value=sample_pdf(1)) as download:
            result = self.library.ask_paper("1706.03762", "What do the experiments report?", "memory accuracy")
            self.assertTrue(result["matches_found"])
            download.assert_called_once_with("1706.03762v7")
        with closing(self.library.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM pdf_readings").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM paper_summaries").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
