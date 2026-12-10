from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from library import Library, paper_id, saved_id
from pdf_reader import extract_pdf, make_source, MAX_PDF_BYTES
from sources import markdown_link
from test_pdf import sample_pdf
from test_library import PAPER


class LocalPdfTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.library = Library(self.root / "library (with spaces)")
        self.input = self.root / "Draft paper.PDF"
        self.data = sample_pdf(2)
        self.input.write_bytes(self.data)

    def import_one(self, **kwargs):
        return self.library.import_pdf(str(self.input), **kwargs)

    def dump(self):
        with closing(self.library.connect()) as db:
            return list(db.iterdump())

    def test_import_copies_original_extracts_pages_and_survives_source_removal(self):
        with patch("pdf_reader.download_pdf", side_effect=AssertionError("Offline")), \
                patch("library.fetch_papers", side_effect=AssertionError("Offline")):
            result = self.import_one(title="Local memory study", authors=["Example Author"], note="Read this")
            identifier = result["document_id"]
            self.assertEqual(identifier, "local:" + sha256(self.data).hexdigest())
            self.assertEqual(self.input.read_bytes(), self.data)
            self.assertEqual(Path(result["paper"]["pdf_url"]).read_bytes(), self.data)
            self.input.unlink()
            reopened = Library(self.library.directory)
            paper = reopened.list_saved()["papers"][0]
            self.assertEqual(paper["title"], "Local memory study")
            self.assertEqual(paper["authors"], ["Example Author"])
            self.assertEqual(paper["note"], "Read this")
            self.assertEqual(paper["status"], "unread")
            self.assertIsNone(paper["saved_summary"])
            answer = reopened.ask_paper(identifier, "memory accuracy")
            self.assertTrue(answer["matches_found"])
            self.assertEqual(answer["source_type"], "local_pdf")
            page = reopened.read_pdf_page(identifier, 2)
            self.assertIn("Page 2.", page["text"])
            self.assertIn("#page=2", page["citation"])
            self.assertNotIn("arxiv.org", page["citation"])
            self.assertTrue(page["citation"].startswith("[p. 2](<"))
            with closing(reopened.connect()) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM pdf_readings").fetchone()[0], 0)

    def test_exact_duplicate_preserves_user_data_and_skips_extraction(self):
        result = self.import_one(note="Keep note")
        identifier = result["document_id"]
        self.library.update_tags(identifier, ["Local"])
        self.library.set_status(identifier, "reading")
        prepared = self.library.prepare_summary(identifier)
        for chunk in prepared["remaining_chunks"]:
            self.library.read_pdf(identifier, prepared["read_id"], chunk)
        self.library.save_summary(identifier, "A saved summary.", prepared["source_hash"], "local_pdf", prepared["read_id"])
        before = self.dump()
        renamed = self.root / "renamed.pdf"
        renamed.write_bytes(self.data)
        with patch("local_pdf.extract_pdf", side_effect=AssertionError("Duplicate must not extract")):
            duplicate = self.library.import_pdf(str(renamed), title="Ignore replacement", authors=["Other"], note="Do not overwrite")
        self.assertFalse(duplicate["imported"])
        self.assertTrue(duplicate["already_saved"])
        self.assertEqual(duplicate["document_id"], identifier)
        self.assertEqual(before, self.dump())

    def test_concurrent_duplicate_imports_create_one_record(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.import_one) for _ in range(2)]
            results = [future.result() for future in futures]
        self.assertEqual(sum(result["imported"] for result in results), 1)
        self.assertEqual(self.library.list_saved()["total"], 1)
        self.assertEqual(len(list((self.library.directory / "pdfs").glob("*.pdf"))), 1)
        self.assertFalse(list((self.library.directory / "pdfs").glob("*.tmp")))

    def test_duplicate_of_cached_arxiv_pdf_reuses_existing_entry(self):
        source = make_source(PAPER["arxiv_id"], self.data, extract_pdf(self.data))
        with closing(self.library.connect()) as db, db:
            db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)", ("1706.03762", json.dumps(PAPER), "Keep", "2026-01-01"))
            db.execute("INSERT INTO pdf_sources VALUES (?, ?)", ("1706.03762", json.dumps(source)))
        result = self.import_one()
        self.assertTrue(result["already_saved"])
        self.assertEqual(result["document_id"], PAPER["arxiv_id"])
        self.assertEqual(self.library.list_saved()["total"], 1)

    def test_metadata_changes_preserve_source_summary_and_progress(self):
        identifier = self.import_one()["document_id"]
        self.library.set_status(identifier, "read")
        self.library.update_tags(identifier, ["test"])
        prepared = self.library.prepare_summary(identifier, "local_pdf")
        self.library.save_summary(identifier, "Summary", prepared["source_hash"], "local_pdf", prepared["read_id"])
        with closing(self.library.connect()) as db:
            tables = {name: db.execute("SELECT * FROM " + name).fetchall() for name in ("pdf_sources", "paper_summaries", "summary_provenance", "reading_progress", "paper_tags")}
        result = self.library.update_metadata(identifier, title="Corrected title", authors=["Jane Example", "Alex Example"])
        self.assertTrue(result["updated"])
        self.assertFalse(self.library.update_metadata(identifier, title="Corrected title")["updated"])
        paper = self.library.list_saved(query="Corrected")["papers"][0]
        self.assertEqual(paper["status"], "read")
        self.assertEqual(paper["saved_summary"]["source_type"], "local_pdf")
        with closing(self.library.connect()) as db:
            self.assertEqual(tables, {name: db.execute("SELECT * FROM " + name).fetchall() for name in tables})
        self.assertEqual(self.library.update_metadata(identifier, authors=[])["paper"]["authors"], [])
        self.assertEqual(self.input.read_bytes(), self.data)

    def test_search_and_markdown_use_local_links_and_separate_metadata(self):
        identifier = self.import_one(title="Offline study", note="Unique note marker")["document_id"]
        results = self.library.search_saved("memory accuracy", scope="pdf", match="all")
        self.assertEqual(results["coverage"]["pdfs_searched"], 1)
        for hit in results["results"]:
            self.assertEqual(hit["document_origin"], "local_pdf")
            self.assertEqual(hit["arxiv_id"], identifier)
            self.assertNotIn("arxiv.org", hit["citation"])
        self.assertIsNone(self.library.search_saved("unique", scope="notes")["results"][0]["citation"])
        prepared = self.library.prepare_summary(identifier)
        self.library.save_summary(identifier, "PDF summary", prepared["source_hash"], "local_pdf", prepared["read_id"])
        exported = self.library.export_markdown()
        content = Path(exported["path"]).read_text(encoding="utf-8")
        self.assertIn("Local document", content)
        self.assertIn("full PDF text", content)
        self.assertNotIn("arxiv.org", content)
        self.assertNotIn("Original arXiv abstract", content)
        self.assertIn("[Open PDF](<", content)

    def test_mixed_local_and_arxiv_comparison_checks_page_quotes(self):
        identifier = self.import_one()["document_id"]
        source = make_source(PAPER["arxiv_id"], self.data, extract_pdf(self.data))
        with closing(self.library.connect()) as db, db:
            db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)", ("1706.03762", json.dumps(PAPER), "", "2026-01-01"))
            db.execute("INSERT INTO pdf_sources VALUES (?, ?)", ("1706.03762", json.dumps(source)))
        comparison = self.library.compare_papers([identifier, PAPER["arxiv_id"]], [{"label": "Results", "search_query": "memory accuracy"}])
        cells = []
        for paper in comparison["papers"]:
            hit = paper["criteria"][0]["passages"][0]
            cells.append({"arxiv_id": paper["arxiv_id"], "text": "Reports memory results. [[p:1]]", "evidence": [{"page": 1, "quote": hit["text"][:100]}]})
        exported = self.library.export_comparison(comparison["comparison_id"], [{"criterion": "Results", "cells": cells}])
        self.assertIn("https://arxiv.org/pdf/1706.03762v7#page=1", exported["markdown"])
        self.assertNotIn("arxiv.org/pdf/local:", exported["markdown"])
        self.assertIn("[p. 1](<", exported["markdown"])
        cells[0]["evidence"][0]["quote"] = "Invented result that is not in the PDF."
        with self.assertRaisesRegex(ValueError, "not found"):
            self.library.export_comparison(comparison["comparison_id"], [{"criterion": "Results", "cells": cells}])

    def test_summary_requires_complete_reading_and_correct_source_type(self):
        self.input.write_bytes(sample_pdf(8))
        identifier = self.import_one()["document_id"]
        prepared = self.library.prepare_summary(identifier)
        self.assertTrue(prepared["remaining_chunks"])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.library.save_summary(identifier, "Too early", prepared["source_hash"], "local_pdf", prepared["read_id"])
        for index in prepared["remaining_chunks"]:
            self.library.read_pdf(identifier, prepared["read_id"], index)
        result = self.library.save_summary(identifier, "Complete summary", prepared["source_hash"], "local_pdf", prepared["read_id"])
        self.assertTrue(result["saved"])
        self.assertEqual(result["saved_summary"]["source_type"], "local_pdf")
        for source_type in ("arxiv_abstract", "arxiv_pdf"):
            with self.assertRaises(ValueError):
                self.library.prepare_summary(identifier, source_type)
            with self.assertRaises(ValueError):
                self.library.save_summary(identifier, "Wrong origin", prepared["source_hash"], source_type, prepared["read_id"])

    def test_folder_reports_partial_failures_duplicates_and_pagination_without_recursion(self):
        folder = self.root / "batch"
        folder.mkdir()
        (folder / "a.pdf").write_bytes(self.data)
        (folder / "b.PDF").write_bytes(self.data)
        (folder / "c.pdf").write_bytes(b"Not a PDF")
        (folder / "nested").mkdir()
        (folder / "nested/deep.pdf").write_bytes(sample_pdf(1))
        (folder / "ignore.txt").write_text("Ignore")
        first = self.library.import_folder(str(folder), limit=2)
        self.assertEqual(first["total_pdf_entries"], 3)
        self.assertEqual(first["imported_count"], 1)
        self.assertEqual(first["duplicate_count"], 1)
        self.assertEqual(first["next_offset"], 2)
        second = self.library.import_folder(str(folder), offset=2)
        self.assertEqual(second["failed_count"], 1)
        self.assertIsNone(second["next_offset"])
        self.assertEqual(self.library.list_saved()["total"], 1)
        self.assertEqual(self.library.import_folder(str(folder), offset=100)["results"], [])

    def test_invalid_and_encrypted_or_scanned_files_leave_no_library_records(self):
        for data in (b"Not PDF", sample_pdf(1, encrypted=True), sample_pdf(1, blank_last=True), b"%PDF- broken"):
            self.input.write_bytes(data)
            with self.subTest(data_length=len(data)), self.assertRaises(ValueError):
                self.import_one()
            self.assertEqual(self.library.list_saved()["total"], 0)
        self.assertFalse((self.library.directory / "pdfs").exists())

    def test_invalid_paths_and_metadata_rejected_before_extraction(self):
        with patch("local_pdf.extract_pdf") as extract:
            for path in ("relative.pdf", "https://example.org/doc.pdf", "//server/share/doc.pdf", str(self.root), str(self.root / "absent.pdf")):
                with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                    self.library.import_pdf(path)
            for args in ({"title": ""}, {"authors": "Jane"}, {"authors": [""]}, {"note": "x" * 5001}, {"title": "bad\ntitle"}):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    self.import_one(**args)
            extract.assert_not_called()
        for args in ({"limit": True}, {"limit": 11}, {"offset": -1}):
            with self.assertRaises(ValueError):
                self.library.import_folder(str(self.root), **args)
        with self.assertRaises(ValueError):
            self.library.update_metadata("1706.03762", title="No")
        with self.assertRaises(ValueError):
            paper_id("local:" + "a" * 64)
        with self.assertRaises(ValueError):
            saved_id("local:../../secret")

    def test_oversized_file_rejected_without_extraction(self):
        with self.input.open("wb") as output:
            output.write(b"%PDF-")
            output.truncate(MAX_PDF_BYTES + 1)
        with patch("local_pdf.extract_pdf") as extract:
            with self.assertRaisesRegex(ValueError, "25 MiB"):
                self.import_one()
            extract.assert_not_called()

    def test_symlinks_are_rejected(self):
        link = self.root / "link.pdf"
        try:
            link.symlink_to(self.input)
        except OSError:
            self.skipTest("Creating symlinks requires privileges on this platform")
        with self.assertRaisesRegex(ValueError, "Symbolic"):
            self.library.import_pdf(str(link))

    def test_low_text_pages_block_full_summary_but_keep_readable_pages(self):
        self.input.write_bytes(sample_pdf(2, blank_last=True))
        identifier = self.import_one()["document_id"]
        prepared = self.library.prepare_summary(identifier)
        self.assertEqual(prepared["low_text_pages"], [2])
        with self.assertRaisesRegex(ValueError, "missing or unreliable"):
            self.library.save_summary(identifier, "Incomplete", prepared["source_hash"], "local_pdf", prepared["read_id"])
        self.assertTrue(self.library.read_pdf_page(identifier, 2)["low_text"])

    def test_missing_or_tampered_managed_pdf_is_reported_and_reimport_repairs_it(self):
        result = self.import_one(note="Preserve")
        identifier = result["document_id"]
        path = Path(result["paper"]["pdf_url"])
        for broken in (None, b"%PDF- changed"):
            if broken is None:
                path.unlink()
            else:
                path.write_bytes(broken)
            with self.assertRaisesRegex(ValueError, "missing or changed"):
                self.library.read_pdf_page(identifier, 1)
            search = self.library.search_saved("memory", scope="pdf")
            self.assertEqual(search["count"], 0)
            self.assertEqual(search["coverage"]["pdfs_skipped"], 1)
            self.assertTrue(self.import_one()["already_saved"])
            self.assertEqual(path.read_bytes(), self.data)
        self.assertEqual(self.library.list_saved()["papers"][0]["note"], "Preserve")
        with closing(self.library.connect()) as db, db:
            db.execute("DELETE FROM pdf_sources WHERE paper_id=?", (identifier,))
        restored = self.import_one(title="Ignored replacement")
        self.assertTrue(restored["restored_cache"])
        self.assertEqual(self.library.list_saved()["papers"][0]["title"], "Draft paper")
        self.assertIn("Page 1.", self.library.read_pdf_page(identifier, 1)["text"])

    def test_moving_library_rebuilds_local_paths_without_changing_identity(self):
        result = self.import_one()
        identifier = result["document_id"]
        prepared = self.library.prepare_summary(identifier)
        self.library.save_summary(identifier, "Summary", prepared["source_hash"], "local_pdf", prepared["read_id"])
        moved = self.root / "moved library"
        shutil.move(str(self.library.directory), moved)
        moved = moved.resolve()
        library = Library(moved)
        paper = library.list_saved()["papers"][0]
        self.assertTrue(paper["pdf_url"].startswith(moved.as_posix()))
        self.assertEqual(paper["saved_summary"]["source_url"], paper["pdf_url"])
        page = library.read_pdf_page(identifier, 1)
        self.assertTrue(page["page_url"].startswith(moved.as_posix()))
        self.assertEqual(page["source_hash"], prepared["source_hash"])
        self.assertIn(moved.as_posix(), library.search_saved("memory", scope="pdf")["results"][0]["page_url"])
        self.assertEqual(library.import_pdf(str(self.input))["paper"]["pdf_url"], paper["pdf_url"])

    def test_local_link_encodes_reserved_path_characters_and_keeps_page_fragment(self):
        link = markdown_link("p. 2", "/tmp/research #1 (draft)%/paper.pdf#page=2")
        self.assertEqual(link, "[p. 2](</tmp/research %231 (draft)%25/paper.pdf#page=2>)")

    def test_reimport_restores_invalid_cache_preserving_metadata(self):
        identifier = self.import_one(title="Keep this title", note="Keep note")["document_id"]
        with closing(self.library.connect()) as db, db:
            db.execute("UPDATE pdf_sources SET payload='{}' WHERE paper_id=?", (identifier,))
        with self.assertRaisesRegex(ValueError, "cache is invalid.*Reimport"):
            self.library.read_pdf_page(identifier, 1)
        result = self.import_one(title="Must not replace")
        self.assertTrue(result["restored_cache"])
        self.assertEqual(result["paper"]["title"], "Keep this title")
        self.assertTrue(self.library.search_saved("memory", scope="pdf")["matches_found"])


if __name__ == "__main__":
    unittest.main()
