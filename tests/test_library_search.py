from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from library import Library
from pdf_qa import pdf_pages


class LibrarySearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.library = Library(Path(self.temp.name))
        self.papers = [
            {"arxiv_id": "2301.00001v2", "title": "Memory architecture", "authors": ["Ada Example"],
             "summary": "An abstract about document retrieval."},
            {"arxiv_id": "2301.00002v1", "title": "Long context agents", "authors": ["Robin Sample"],
             "summary": "An abstract about reasoning."},
            {"arxiv_id": "2301.00003v3", "title": "Uncached paper", "authors": [], "summary": "No PDF yet."},
        ]
        self.sources = {
            "2301.00001": {"arxiv_id": "2301.00001v2", "source_hash": "a" * 64, "page_count": 3,
                "source_url": "https://arxiv.org/pdf/2301.00001v2", "low_text_pages": [3],
                "limitations": "Text only; figures are not interpreted.",
                "chunks": [[{"page": 1, "text": "Café memory with retrieval. An archi-\ntecture for agents."},
                            {"page": 2, "text": "Needle benchmark accuracy is 87.5%. "}],
                           [{"page": 2, "text": "The evaluation uses synthetic questions only."},
                            {"page": 3, "text": "Needle figure"}]]},
            "2301.00002": {"arxiv_id": "2301.00002v1", "source_hash": "b" * 64, "page_count": 1,
                "source_url": "https://arxiv.org/pdf/2301.00002v1", "low_text_pages": [],
                "limitations": "Text only.",
                "chunks": [[{"page": 1, "text": "Needle benchmark accuracy is 80%. Synthetic evaluation."}]]},
        }
        with closing(self.library.connect()) as db, db:
            for index, paper in enumerate(self.papers, 1):
                base = paper["arxiv_id"].split("v")[0]
                db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)",
                           (base, json.dumps(paper), "Revisit calibration before writing the review." if index == 1 else "", f"2026-01-0{index}"))
            for base, source in self.sources.items():
                db.execute("INSERT INTO pdf_sources VALUES (?, ?)", (base, json.dumps(source)))
        self.library.update_tags("2301.00001", ["Memory systems"])
        self.library.set_status("2301.00001", "reading")
        source = self.library.prepare_summary("2301.00001")
        self.library.save_summary("2301.00001", "A saved synthesis about ablation uncertainty.", source["source_hash"])

    def replace_source(self, base, source):
        with closing(self.library.connect()) as db, db:
            db.execute("UPDATE pdf_sources SET payload=? WHERE paper_id=?", (json.dumps(source), base))

    def test_pdf_hits_span_papers_and_preserve_exact_versioned_page_evidence_offline(self):
        with patch.object(self.library, "_pdf_source", side_effect=AssertionError("No downloads")), \
                patch("library.fetch_papers", side_effect=AssertionError("No metadata requests")):
            result = self.library.search_saved("needle benchmark accuracy", scope="pdf", match="all")
        self.assertEqual({hit["arxiv_id"] for hit in result["results"]}, {"2301.00001v2", "2301.00002v1"})
        for hit in result["results"]:
            source = self.sources[hit["arxiv_id"].split("v")[0]]
            self.assertEqual(hit["text"], pdf_pages(source)[hit["page"]][hit["start"]:hit["end"]])
            self.assertEqual(hit["page_url"], f"https://arxiv.org/pdf/{hit['arxiv_id']}#page={hit['page']}")
            self.assertEqual(hit["source_hash"], source["source_hash"])
            self.assertIn(hit["page_url"], hit["citation"])
        first = next(hit for hit in result["results"] if hit["arxiv_id"] == "2301.00001v2")
        self.assertIn("synthetic questions only", first["text"])
        self.assertEqual(first["page"], 2)

    def test_all_text_fields_searchable_without_fabricating_page_references(self):
        for query, field, scope in [("architecture", "title", "metadata"), ("ada", "authors", "metadata"),
                                    ("document", "abstract", "metadata"), ("calibration", "note", "notes"),
                                    ("ablation", "saved_summary", "summaries")]:
            with self.subTest(field=field):
                hits = self.library.search_saved(query, scope=scope)["results"]
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["source_type"], field)
                for key in ("page", "page_url", "citation"):
                    self.assertIsNone(hits[0][key])
                self.assertTrue(self.library.search_saved(query)["matches_found"])

    def test_combined_tag_status_and_scope_filters_match_list_semantics(self):
        result = self.library.search_saved("needle", scope="pdf", tag=" MEMORY   systems ", status="reading")
        self.assertEqual(result["coverage"]["papers_considered"], 1)
        self.assertTrue(result["results"])
        self.assertTrue(all(hit["arxiv_id"] == "2301.00001v2" for hit in result["results"]))
        self.assertEqual(result["results"][0]["tags"], ["Memory systems"])
        self.assertEqual(self.library.search_saved("needle", tag="Memory systems", status="read")["total_passages"], 0)
        self.assertEqual(self.library.search_saved("needle", tag="%' OR 1=1 --")["total_passages"], 0)

    def test_ranking_uses_global_corpus_and_pagination_is_stable(self):
        complete = self.library.search_saved("needle benchmark accuracy", scope="pdf", limit=20)
        self.assertEqual(len(complete["results"][0]["matched_terms"]), 3)
        pages, offset = [], 0
        while offset is not None:
            page = self.library.search_saved("needle benchmark accuracy", scope="pdf", limit=1, offset=offset)
            pages.extend(page["results"])
            offset = page["next_offset"]
        self.assertEqual(pages, complete["results"])
        self.assertEqual(len(pages), complete["total_passages"])
        beyond = self.library.search_saved("needle", scope="pdf", offset=100)
        self.assertEqual(beyond["results"], [])
        self.assertIsNone(beyond["next_offset"])

    def test_missing_stale_and_corrupt_pdfs_are_reported_without_hiding_metadata(self):
        self.sources["2301.00001"]["arxiv_id"] = "2301.00001v1"
        self.replace_source("2301.00001", self.sources["2301.00001"])
        with closing(self.library.connect()) as db, db:
            db.execute("UPDATE pdf_sources SET payload='broken JSON' WHERE paper_id='2301.00002'")
        result = self.library.search_saved("memory")
        self.assertEqual(result["coverage"]["pdfs_searched"], 0)
        self.assertEqual(result["coverage"]["pdfs_skipped"], 2)
        self.assertEqual(result["coverage"]["pdfs_not_cached"], 1)
        self.assertEqual({item["reason"] for item in result["coverage"]["unavailable_pdf_examples"]},
                         {"not_cached", "version_mismatch", "invalid_cache"})
        self.assertEqual(result["results"][0]["source_type"], "title")
        self.assertEqual(self.library.search_saved("needle", scope="pdf")["results"], [])

    def test_canonical_citations_ignore_cached_urls_and_low_text_is_visible(self):
        self.sources["2301.00001"]["source_url"] = "https://wrong.example/page"
        self.replace_source("2301.00001", self.sources["2301.00001"])
        result = self.library.search_saved("figure", scope="pdf")
        self.assertEqual(result["results"][0]["page_url"], "https://arxiv.org/pdf/2301.00001v2#page=3")
        self.assertTrue(result["results"][0]["low_text"])
        self.assertIn("figures", result["results"][0]["limitations"])
        self.assertEqual(result["coverage"]["pdfs_with_low_text_pages"], 1)

    def test_unicode_hyphenation_and_match_all(self):
        result = self.library.search_saved("CAFÉ ARCHITECTURE", scope="pdf", match="all")
        self.assertEqual(result["count"], 1)
        self.assertIn("archi-\ntecture", result["results"][0]["text"])
        self.assertFalse(self.library.search_saved("café missingterm", match="all")["matches_found"])
        self.assertTrue(self.library.search_saved("café missingterm", match="any")["matches_found"])

    def test_no_match_and_empty_library_explain_search_coverage(self):
        result = self.library.search_saved("nonexistentword")
        self.assertEqual(result["results"], [])
        self.assertFalse(result["matches_found"])
        self.assertEqual(result["coverage"]["papers_considered"], 3)
        self.assertEqual(result["coverage"]["pdfs_not_cached"], 1)
        self.assertIn("does NOT prove", result["guidance"])
        empty = Library(Path(self.temp.name) / "empty").search_saved("memory")
        self.assertEqual(empty["total_passages"], 0)
        self.assertEqual(empty["coverage"]["papers_considered"], 0)

    def test_search_reads_fresh_notes_and_summaries_without_changing_persistent_data(self):
        reading = self.library.prepare_summary("2301.00001", "arxiv_pdf")
        with closing(self.library.connect()) as db:
            before = list(db.iterdump())
        self.library.search_saved("needle")
        self.library.search_saved("ablation", scope="summaries")
        with closing(self.library.connect()) as db:
            self.assertEqual(list(db.iterdump()), before)
            self.assertEqual(db.execute("SELECT served FROM pdf_readings WHERE read_id=?", (reading["read_id"],)).fetchone()[0], "[0]")
        with closing(self.library.connect()) as db, db:
            db.execute("UPDATE papers SET note='Freshly revised note' WHERE id='2301.00001'")
        self.assertFalse(self.library.search_saved("calibration", scope="notes")["matches_found"])
        self.assertTrue(self.library.search_saved("revised", scope="notes")["matches_found"])
        source = self.library.prepare_summary("2301.00001")
        self.library.save_summary("2301.00001", "Updated synthesis on robustness.", source["source_hash"])
        self.assertFalse(self.library.search_saved("ablation", scope="summaries")["matches_found"])
        self.assertTrue(self.library.search_saved("robustness", scope="summaries")["matches_found"])

    def test_invalid_arguments_fail_before_accessing_storage(self):
        invalid = [{"query": ""}, {"query": "what is the"}, {"query": "x" * 501},
                   {"limit": True}, {"limit": 21}, {"offset": -1}, {"offset": 1001},
                   {"scope": "internet"}, {"match": "semantic"}, {"status": "done"}, {"tag": ""}]
        with patch.object(self.library, "connect") as connect:
            for arguments in invalid:
                with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                    self.library.search_saved(**{"query": "memory", **arguments})
            connect.assert_not_called()

    def test_metadata_search_does_not_claim_pdf_coverage(self):
        result = self.library.search_saved("memory", scope="metadata")
        self.assertFalse(result["coverage"]["pdf_search_requested"])
        self.assertEqual(result["coverage"]["pdfs_searched"], 0)
        self.assertEqual(result["coverage"]["unavailable_pdf_examples"], [])

    def test_long_pdf_pages_are_searchable_beyond_first_excerpt(self):
        content = ("Unrelated filler text. " * 200) + " raremarker needle accuracy"
        source = self.sources["2301.00002"]
        source["chunks"] = [[{"page": 1, "text": content[:3000]}], [{"page": 1, "text": content[3000:]}]]
        self.replace_source("2301.00002", source)
        result = self.library.search_saved("raremarker", scope="pdf")
        self.assertEqual(result["count"], 1)
        self.assertGreater(result["results"][0]["start"], 1800)
        self.assertEqual(result["results"][0]["page"], 1)

    def test_truncated_cached_pages_are_skipped_instead_of_claiming_full_coverage(self):
        source = self.sources["2301.00002"]
        source["page_count"] = 2
        self.replace_source("2301.00002", source)
        result = self.library.search_saved("needle", scope="pdf")
        self.assertEqual(result["coverage"]["pdfs_skipped"], 1)
        self.assertFalse(any(hit["arxiv_id"] == "2301.00002v1" for hit in result["results"]))

    def test_large_libraries_report_totals_and_stop_at_supported_pagination_boundary(self):
        with closing(self.library.connect()) as db, db:
            for index in range(1025):
                identifier = f"2401.{index:05d}"
                paper = {"arxiv_id": identifier, "title": "Pagination fixture", "authors": [], "summary": ""}
                db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)",
                           (identifier, json.dumps(paper), "Paginationkeyword", "2026-01-01"))
        result = self.library.search_saved("paginationkeyword", scope="notes", offset=1000, limit=20)
        self.assertEqual(result["total_passages"], 1025)
        self.assertEqual(result["count"], 20)
        self.assertTrue(result["has_more"])
        self.assertTrue(result["pagination_limit_reached"])
        self.assertIsNone(result["next_offset"])
        coverage = self.library.search_saved("paginationkeyword")["coverage"]
        self.assertEqual(coverage["pdfs_not_cached"], 1026)
        self.assertEqual(len(coverage["unavailable_pdf_examples"]), 20)


if __name__ == "__main__":
    unittest.main()
