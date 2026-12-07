from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from library import Library
from pdf_reader import ArxivRedirects, CHUNK_SIZE, download_pdf, extract_document, extract_pdf, make_source
from test_library import PAPER


def sample_pdf(pages=8, blank_last=False, encrypted=False):
    import pymupdf

    with pymupdf.open() as document:
        for i in range(pages):
            page = document.new_page()
            if blank_last and i == pages - 1:
                continue
            lines = [f"Page {i+1}. Methods and results for our paper."]
            lines += [f"Experiment {n}: memory accuracy improved with retrieved context in this synthetic test." for n in range(45)]
            page.insert_text((36, 36), "\n".join(lines), fontsize=9)
        if encrypted:
            return document.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="reader")
        return document.tobytes()


class PdfTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.library = Library(Path(self.temp.name))
        with closing(self.library.connect()) as db, db:
            db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)", ("1706.03762", json.dumps(PAPER), "keep note", "2026-12-07"))

    def test_real_pdf_worker_extracts_all_pages_and_rejects_unreadable_files(self):
        extracted = extract_pdf(sample_pdf(3))
        self.assertEqual(extracted["page_count"], 3)
        self.assertEqual(extracted["low_text_pages"], [])
        for i, page in enumerate(extracted["pages"], 1):
            self.assertIn(f"Page {i}.", page["text"])
            self.assertIn("Experiment 44:", page["text"])
        for data in (b"not a PDF", b"%PDF-1.7\ntruncated", sample_pdf(1, blank_last=True), sample_pdf(1, encrypted=True)):
            with self.subTest(data=data[:20]), self.assertRaises(ValueError):
                extract_pdf(data)
        with patch("pdf_reader.subprocess.run", side_effect=subprocess.TimeoutExpired("reader", 60)):
            with self.assertRaisesRegex(ValueError, "exceeded 60"):
                extract_pdf(sample_pdf(1))

    def test_limits_and_low_text_pages_are_not_silently_truncated(self):
        data = sample_pdf(2, blank_last=True)
        self.assertEqual(extract_document(data)["low_text_pages"], [2])
        with patch("pdf_reader.MAX_PAGES", 1), self.assertRaisesRegex(ValueError, "200 pages"):
            extract_document(data)
        with patch("pdf_reader.MAX_TEXT", 100), self.assertRaisesRegex(ValueError, "nothing was truncated"):
            extract_document(data)

    def test_two_column_text_does_not_interleave_paragraphs(self):
        import pymupdf
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((40, 50), "Left column starts here.\nLeft column ends here with a complete sentence.", fontsize=9)
            page.insert_text((310, 50), "Right column starts here.\nRight column ends here with another sentence.", fontsize=9)
            extracted = extract_document(document.tobytes())["pages"][0]["text"]
        self.assertLess(extracted.index("Left column ends"), extracted.index("Right column starts"))

    def test_chunks_preserve_all_characters_including_oversized_page(self):
        extracted = {"pages": [{"page": 1, "text": "x" * (CHUNK_SIZE * 2 + 9)}, {"page": 2, "text": "second"}],
                     "page_count": 2, "low_text_pages": [], "extractor": "test", "limitations": "text"}
        source = make_source("1706.03762v7", b"pdf", extracted)
        chunks = source["chunks"]
        self.assertEqual("".join(p["text"] for chunk in chunks for p in chunk), "x" * (CHUNK_SIZE * 2 + 9) + "second")
        self.assertTrue(all(sum(len(p["text"]) for p in chunk) <= CHUNK_SIZE for chunk in chunks))

    def test_full_pdf_summary_requires_complete_independent_reading_and_survives_reopen(self):
        self.library.update_tags("1706.03762", ["NLP"])
        self.library.set_status("1706.03762", "reading")
        abstract = self.library.prepare_summary("1706.03762")
        old = self.library.save_summary("1706.03762", "Original abstract summary", abstract["source_hash"])["saved_summary"]
        before = self.library.list_saved()["papers"][0]
        with patch("pdf_reader.download_pdf", return_value=sample_pdf()) as download:
            prepared = self.library.prepare_summary("1706.03762", "arxiv_pdf")
            self.assertEqual(prepared["source_type"], "arxiv_pdf")
            self.assertTrue(Path(prepared["pdf_path"]).read_bytes().startswith(b"%PDF-"))
            self.assertTrue(prepared["remaining_chunks"])
            with self.assertRaisesRegex(ValueError, "incomplete"):
                self.library.save_summary("1706.03762", "too soon", prepared["source_hash"], "arxiv_pdf", prepared["read_id"])
            self.assertEqual(self.library.list_saved()["papers"][0]["saved_summary"], old)
            another = self.library.prepare_summary("1706.03762", "arxiv_pdf")
            self.assertNotEqual(another["read_id"], prepared["read_id"])
            for chunk in prepared["remaining_chunks"]:
                result = self.library.read_pdf("1706.03762", prepared["read_id"], chunk)
            self.assertTrue(result["all_chunks_read"])
            self.assertTrue(result["can_save_full_text_summary"])
            with self.assertRaisesRegex(ValueError, "incomplete"):
                self.library.save_summary("1706.03762", "other reading", another["source_hash"], "arxiv_pdf", another["read_id"])
            text = "Methods and results: pages 1-8. Limits: PDF text only."
            saved = self.library.save_summary("1706.03762", text, prepared["source_hash"], "arxiv_pdf", prepared["read_id"])
            self.assertEqual(saved["saved_summary"]["page_count"], 8)
            self.assertEqual(saved["saved_summary"]["source_url"], "https://arxiv.org/pdf/1706.03762v7")
            same = self.library.save_summary("1706.03762", text, prepared["source_hash"], "arxiv_pdf", prepared["read_id"])
            self.assertTrue(same["unchanged"])
            download.assert_called_once_with("1706.03762v7")
        reopened = Library(self.library.directory)
        paper = reopened.list_saved(query="Methods")["papers"][0]
        self.assertEqual({**paper, "saved_summary": old}, before)
        self.assertEqual(reopened.prepare_summary("1706.03762")["saved_summary"], saved["saved_summary"])
        with patch("pdf_reader.download_pdf", side_effect=OSError("offline")):
            self.assertEqual(reopened.prepare_summary("1706.03762", "arxiv_pdf")["source_hash"], prepared["source_hash"])
        exported = Path(reopened.export_markdown(include_abstracts=False)["path"]).read_text(encoding="utf-8")
        self.assertIn("full PDF text", exported)
        self.assertIn("PDF pages: 8", exported)
        self.assertNotIn("AI, based on abstract", exported)
        # Switching back to an explicitly requested abstract summary drops PDF provenance.
        switched = reopened.save_summary("1706.03762", "Abstract again", abstract["source_hash"])
        self.assertEqual(switched["saved_summary"]["source_type"], "arxiv_abstract")
        self.assertNotIn("page_count", switched["saved_summary"])

    def test_unreadable_page_missing_reading_and_wrong_source_preserve_summary(self):
        abstract = self.library.prepare_summary("1706.03762")
        old = self.library.save_summary("1706.03762", "Keep", abstract["source_hash"])["saved_summary"]
        with patch("pdf_reader.download_pdf", return_value=sample_pdf(2, blank_last=True)):
            prepared = self.library.prepare_summary("1706.03762", "arxiv_pdf")
        self.assertFalse(prepared["can_save_full_text_summary"])
        for read_id in (None, "unknown", prepared["read_id"]):
            with self.subTest(read_id=read_id), self.assertRaises(ValueError):
                self.library.save_summary("1706.03762", "bad", prepared["source_hash"], "arxiv_pdf", read_id)
        for index in (-1, True, 1001, prepared["chunk_count"]):
            with self.subTest(index=index), self.assertRaises(ValueError):
                self.library.read_pdf("1706.03762", prepared["read_id"], index)
        with self.assertRaises(ValueError):
            self.library.read_pdf("2301.00001", prepared["read_id"], 0)
        with self.assertRaises(ValueError):
            self.library.prepare_summary("1706.03762", "full")
        with self.assertRaises(ValueError):
            self.library.save_summary("1706.03762", "bad", abstract["source_hash"], "full")
        self.assertEqual(self.library.list_saved()["papers"][0]["saved_summary"], old)

    def test_failed_download_does_not_cache_or_change_summary(self):
        abstract = self.library.prepare_summary("1706.03762")
        old = self.library.save_summary("1706.03762", "Keep", abstract["source_hash"])["saved_summary"]
        with patch("pdf_reader.download_pdf", side_effect=ValueError("not a PDF")):
            with self.assertRaises(ValueError):
                self.library.prepare_summary("1706.03762", "arxiv_pdf")
        with closing(self.library.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM pdf_sources").fetchone()[0], 0)
        self.assertEqual(self.library.list_saved()["papers"][0]["saved_summary"], old)

    def test_download_validates_pdf_size_and_redirect_destination(self):
        with patch("pdf_reader.build_opener") as opener:
            opener.return_value.open.return_value = BytesIO(b"%PDF-1.7\ntest")
            self.assertTrue(download_pdf("1706.03762v7").startswith(b"%PDF-"))
            opener.return_value.open.return_value = BytesIO(b"<html>error</html>")
            with self.assertRaisesRegex(ValueError, "did not return a PDF"):
                download_pdf("1706.03762v7")
            opener.return_value.open.return_value = BytesIO(b"%PDF-" + b"x" * 100)
            with patch("pdf_reader.MAX_PDF_BYTES", 30), self.assertRaisesRegex(ValueError, "25 MiB"):
                download_pdf("1706.03762v7")
        redirects = ArxivRedirects("1706.03762v7")
        req = Request("https://arxiv.org/pdf/1706.03762v7")
        for url in ("http://arxiv.org/pdf/1706.03762v7", "https://evil.test/pdf/1706.03762v7", "https://arxiv.org/pdf/2301.00001", "https://arxiv.org/pdf/1706.03762v7?x=1"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                redirects.redirect_request(req, None, 302, "Found", {}, url)
        self.assertEqual(redirects.redirect_request(req, None, 302, "Found", {}, "https://arxiv.org/pdf/1706.03762v7.pdf").full_url, "https://arxiv.org/pdf/1706.03762v7.pdf")


if __name__ == "__main__":
    unittest.main()
