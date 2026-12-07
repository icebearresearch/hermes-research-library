from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from library import Library
from test_library import PAPER


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.library = Library(Path(self.temp.name))
        self.ids = ["1706.03762v7", "2301.00001v2"]
        self.quotes = ["Alpha method evaluates retrieval on dataset A.",
                       "Beta method evaluates retrieval on dataset B."]
        self.criteria = [{"label": "Method | evaluation", "search_query": "method retrieval dataset"}]
        with closing(self.library.connect()) as db, db:
            for index, identifier in enumerate(self.ids):
                paper = {**PAPER, "arxiv_id": identifier, "title": f"Paper {index + 1} | <study>"}
                source = {
                    "arxiv_id": identifier, "source_hash": str(index + 1) * 64,
                    "source_url": f"https://arxiv.org/pdf/{identifier}", "page_count": 2,
                    "low_text_pages": [1] if index else [], "limitations": "Text only; figures are not interpreted.",
                    "chunks": [[{"page": 1, "text": "Background and motivation."},
                                {"page": 2, "text": self.quotes[index] + " Results are specific to this task."}]],
                }
                base = identifier.split("v")[0]
                db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)",
                           (base, json.dumps(paper), "Keep this note", "2026-12-07"))
                db.execute("INSERT INTO pdf_sources VALUES (?, ?)", (base, json.dumps(source)))

    def prepare(self):
        return self.library.compare_papers(self.ids, self.criteria)

    def rows(self):
        return [{"criterion": self.criteria[0]["label"], "cells": [
            {"arxiv_id": identifier, "text": f"Uses dataset {'AB'[index]}.",
             "evidence": [{"page": 2, "quote": self.quotes[index]}]}
            for index, identifier in enumerate(self.ids)
        ]}]

    def test_offline_comparison_survives_reopen_and_preserves_library(self):
        self.library.update_tags(self.ids[0], ["keep"])
        self.library.set_status(self.ids[0], "reading")
        abstract = self.library.prepare_summary(self.ids[0])
        self.library.save_summary(self.ids[0], "Existing summary", abstract["source_hash"])
        before = self.library.list_saved()
        with patch("pdf_reader.download_pdf", side_effect=AssertionError("offline")):
            prepared = self.prepare()
            first = prepared["papers"][0]["criteria"][0]["passages"][0]
            self.assertEqual(first["page"], 2)
            self.assertIn(self.quotes[0], first["text"])
            self.assertIn("1706.03762v7#page=2", first["citation"])
            reopened = Library(self.library.directory)
            result = reopened.export_comparison(prepared["comparison_id"], self.rows())
        self.assertEqual(result["paper_count"], 2)
        self.assertEqual(result["unsupported_cells"], 0)
        self.assertEqual(Path(result["path"]).read_text(encoding="utf-8"), result["markdown"])
        for identifier in self.ids:
            self.assertIn(f"[p. 2](https://arxiv.org/pdf/{identifier}#page=2)", result["markdown"])
        self.assertIn("Low-text pages: 1", result["markdown"])
        self.assertEqual(before, reopened.list_saved())
        with closing(reopened.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM pdf_readings").fetchone()[0], 0)

    def test_missing_evidence_is_explicit_and_cannot_be_exported_as_an_uncited_claim(self):
        prepared = self.library.compare_papers(self.ids, [{"label": "Power", "search_query": "kilowatt"}])
        self.assertTrue(all(not p["criteria"][0]["passages"] for p in prepared["papers"]))
        rows = [{"criterion": "Power", "cells": [
            {"arxiv_id": identifier, "text": "", "evidence": []} for identifier in self.ids]}]
        result = self.library.export_comparison(prepared["comparison_id"], rows)
        self.assertEqual(result["unsupported_cells"], 2)
        self.assertEqual(result["markdown"].count("Insufficient evidence in the reviewed PDF text."), 2)
        rows[0]["cells"][0]["text"] = "The paper does not discuss power."
        with self.assertRaisesRegex(ValueError, "both text and evidence"):
            self.library.export_comparison(prepared["comparison_id"], rows)

    def test_rejects_wrong_paper_page_quote_and_unversioned_cell_without_writing_files(self):
        prepared = self.prepare()
        cases = [
            {"arxiv_id": self.ids[1]}, {"arxiv_id": "1706.03762"},
            {"evidence": [{"page": 3, "quote": self.quotes[0]}]},
            {"evidence": [{"page": True, "quote": self.quotes[0]}]},
            {"evidence": [{"page": 1, "quote": self.quotes[0]}]},
            {"evidence": [{"page": 2, "quote": self.quotes[1]}]},
            {"evidence": [{"page": 2, "quote": "Invented results with no source in this PDF."}]},
            {"evidence": [{"page": 2, "quote": "method"}]},
            {"evidence": [{"page": 2, "quote": self.quotes[0]}] * 7},
        ]
        for change in cases:
            rows = self.rows()
            rows[0]["cells"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.library.export_comparison(prepared["comparison_id"], rows)
        self.assertFalse((self.library.directory / "exports").exists())

    def test_changed_or_removed_sources_require_new_preparation(self):
        prepared = self.prepare()
        with closing(self.library.connect()) as db:
            original = db.execute("SELECT payload FROM pdf_sources WHERE paper_id='1706.03762'").fetchone()[0]
        for field, value in [("source_hash", "f" * 64), ("arxiv_id", "1706.03762v8")]:
            changed = json.loads(original)
            changed[field] = value
            with closing(self.library.connect()) as db, db:
                db.execute("UPDATE pdf_sources SET payload=? WHERE paper_id='1706.03762'", (json.dumps(changed),))
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "source changed"):
                self.library.export_comparison(prepared["comparison_id"], self.rows())
        with closing(self.library.connect()) as db, db:
            db.execute("DELETE FROM pdf_sources WHERE paper_id='1706.03762'")
        with self.assertRaisesRegex(ValueError, "source is missing"):
            self.library.export_comparison(prepared["comparison_id"], self.rows())

    def test_quote_error_identifies_the_cell_and_page_for_model_recovery(self):
        prepared = self.prepare()
        rows = self.rows()
        rows[0]["cells"][1]["evidence"][0]["quote"] = "This fabricated excerpt does not occur in the paper."
        with self.assertRaises(ValueError) as raised:
            self.library.export_comparison(prepared["comparison_id"], rows)
        message = str(raised.exception)
        self.assertIn("2301.00001v2", message)
        self.assertIn("page 2", message)
        self.assertIn(self.criteria[0]["label"], message)
        self.assertIn("research_read_pdf_page", message)

    def test_pdf_line_hyphenation_is_accepted_but_changed_numbers_and_compounds_are_not(self):
        source_text = "The partic-\nipants compared memory-augmented agents; accuracy was 32.1 percent."
        with closing(self.library.connect()) as db, db:
            source = json.loads(db.execute("SELECT payload FROM pdf_sources WHERE paper_id='1706.03762'").fetchone()[0])
            source["chunks"][0][1]["text"] = source_text
            db.execute("UPDATE pdf_sources SET payload=? WHERE paper_id='1706.03762'", (json.dumps(source),))
        prepared = self.prepare()
        rows = self.rows()
        quote = source_text.replace("partic-\nipants", "participants")
        rows[0]["cells"][0]["evidence"][0]["quote"] = quote
        self.assertTrue(self.library.export_comparison(prepared["comparison_id"], rows)["exported"])
        for changed in (quote.replace("32.1", "92.5"), quote.replace("memory-augmented", "memoryaugmented"),
                        quote.replace("participants", "nonparticipants")):
            rows[0]["cells"][0]["evidence"][0]["quote"] = changed
            with self.subTest(quote=changed), self.assertRaisesRegex(ValueError, "quote was not found"):
                self.library.export_comparison(prepared["comparison_id"], rows)

    def test_bad_selection_and_criteria_fail_before_pdf_download(self):
        selections = [[], self.ids[:1], self.ids * 3, [self.ids[0], "1706.03762"],
                      [self.ids[0], "2302.00001"], [self.ids[0], "https://example.org/paper"]]
        criteria_cases = [[], self.criteria * 7, self.criteria * 2, [{}],
                          [{"label": " ", "search_query": "method"}],
                          [{"label": "Method", "search_query": "the and"}]]
        with patch.object(self.library, "_pdf_source") as download:
            for selected in selections:
                with self.subTest(selected=selected), self.assertRaises(ValueError):
                    self.library.compare_papers(selected)
            for criteria in criteria_cases:
                with self.subTest(criteria=criteria), self.assertRaises(ValueError):
                    self.library.compare_papers(self.ids, criteria)
            download.assert_not_called()

    def test_partial_download_failure_creates_no_comparison_or_export(self):
        original = self.library._pdf_source
        with patch.object(self.library, "_pdf_source", side_effect=[original("1706.03762"), OSError("offline")]):
            with self.assertRaises(OSError):
                self.prepare()
        with closing(self.library.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM comparisons").fetchone()[0], 0)
        self.assertFalse((self.library.directory / "exports").exists())

    def test_export_escapes_table_content_preserves_links_and_never_overwrites(self):
        prepared = self.prepare()
        rows = self.rows()
        rows[0]["cells"][0]["text"] = "Dataset A | B\n<script>bad</script> [click](https://example.org)"
        rows[0]["cells"][0]["evidence"][0]["quote"] = self.quotes[0].replace(" ", "\n  ")
        result = self.library.export_comparison(prepared["comparison_id"], rows, "Title | <table>\ncontinued")
        content = result["markdown"]
        self.assertNotIn("<script>", content)
        self.assertNotIn("[click](", content)
        self.assertIn("&#124;", content)
        table_lines = [line for line in content.splitlines() if line.startswith("|")]
        self.assertEqual(len(table_lines), 3)
        self.assertTrue(all(line.count("|") == 4 for line in table_lines))
        again = self.library.export_comparison(prepared["comparison_id"], rows)
        self.assertNotEqual(again["path"], result["path"])
        self.assertEqual(Path(result["path"]).read_text(encoding="utf-8"), content)

    def test_rows_must_cover_the_exact_prepared_matrix(self):
        prepared = self.prepare()
        missing_cell = self.rows()
        missing_cell[0]["cells"].pop()
        wrong_label = self.rows()
        wrong_label[0]["criterion"] = "Unexpected"
        for rows in ([], self.rows() * 2, missing_cell, wrong_label, None):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.library.export_comparison(prepared["comparison_id"], rows)
        with self.assertRaisesRegex(ValueError, "Unknown comparison"):
            self.library.export_comparison("unknown", self.rows())

    def test_inline_citations_render_next_to_claims_without_duplicate_trailing_links(self):
        prepared = self.prepare()
        rows = self.rows()
        rows[0]["cells"][0]["text"] = "Uses dataset A. [[p:2]] Background is discussed. [[p:1]]"
        rows[0]["cells"][0]["evidence"].append({"page": 1, "quote": "Background and motivation."})
        result = self.library.export_comparison(prepared["comparison_id"], rows)
        line = next(line for line in result["markdown"].splitlines() if line.startswith("| Method"))
        self.assertIn("Uses dataset A\\. [p. 2](https://arxiv.org/pdf/1706.03762v7#page=2) Background", line)
        self.assertEqual(line.count("https://arxiv.org/pdf/1706.03762v7#page=2"), 1)
        self.assertNotIn("[[p:", line)
        self.assertEqual(line.count("|"), 4)

    def test_inline_citations_cannot_add_unverified_pages_or_raw_pdf_links(self):
        prepared = self.prepare()
        for text in ("Claim. [[p:1]]", "Claim. [[p:200]]", "Claim. [[p:two]]",
                     "Claim. [p. 2](https://arxiv.org/pdf/2301.00001v2#page=2)"):
            rows = self.rows()
            rows[0]["cells"][0]["text"] = text
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.library.export_comparison(prepared["comparison_id"], rows)
        self.assertFalse((self.library.directory / "exports").exists())

    def test_five_papers_and_six_criteria_work_without_truncating_matrix(self):
        with closing(self.library.connect()) as db, db:
            paper_data = db.execute("SELECT metadata FROM papers WHERE id='1706.03762'").fetchone()[0]
            source_data = db.execute("SELECT payload FROM pdf_sources WHERE paper_id='1706.03762'").fetchone()[0]
            for number in range(2, 5):
                identifier = f"2301.0000{number}v1"
                self.ids.append(identifier)
                paper, source = json.loads(paper_data), json.loads(source_data)
                paper["arxiv_id"] = source["arxiv_id"] = identifier
                source["source_url"] = f"https://arxiv.org/pdf/{identifier}"
                db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)", (identifier[:-2], json.dumps(paper), "", "2026-12-07"))
                db.execute("INSERT INTO pdf_sources VALUES (?, ?)", (identifier[:-2], json.dumps(source)))
        criteria = [{"label": f"Criterion {index}", "search_query": "method"} for index in range(6)]
        prepared = self.library.compare_papers(self.ids, criteria)
        self.assertEqual(len(prepared["papers"]), 5)
        self.assertTrue(all(len(p["criteria"]) == 6 for p in prepared["papers"]))
        rows = [{"criterion": c["label"], "cells": [
            {"arxiv_id": identifier, "text": "", "evidence": []} for identifier in self.ids]} for c in criteria]
        exported = self.library.export_comparison(prepared["comparison_id"], rows)
        self.assertEqual(exported["unsupported_cells"], 30)


if __name__ == "__main__":
    unittest.main()
