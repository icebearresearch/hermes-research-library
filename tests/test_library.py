import sys
import json
import sqlite3
from contextlib import closing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from library import Library, paper_id, parse_feed


FEED = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
<id>http://arxiv.org/abs/1706.03762v7</id><title>Attention Is All You Need</title>
<author><name>Ashish Vaswani</name></author><summary>Transformer architecture.</summary>
<published>2017-06-12T17:57:34Z</published></entry></feed>'''
PAPER = parse_feed(FEED)[0]


class ResearchLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.library = Library(Path(self.temp.name) / "data")

    def test_feed_has_authors_and_canonical_links(self):
        self.assertEqual(PAPER["authors"], ["Ashish Vaswani"])
        self.assertEqual(PAPER["url"], "https://arxiv.org/abs/1706.03762v7")

    def test_url_and_legacy_identifiers(self):
        self.assertEqual(paper_id("https://arxiv.org/pdf/1706.03762v7.pdf"), "1706.03762v7")
        self.assertEqual(paper_id("hep-th/9901001"), "hep-th/9901001")
        for value in ("https://evil.example/abs/1706.03762", "../secret", "1706.03762?x=1", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                paper_id(value)

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_search_caches_and_does_not_save(self, fetch):
        self.assertEqual(self.library.search("ti:attention")["count"], 1)
        self.library.search("ti:attention")
        fetch.assert_called_once()
        self.assertEqual(self.library.list_saved()["total"], 0)

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_save_survives_reopen_and_preserves_note(self, fetch):
        self.assertFalse(self.library.save("1706.03762", "Read about attention")["already_saved"])
        reopened = Library(self.library.directory)
        result = reopened.save("1706.03762v7")
        self.assertTrue(result["already_saved"])
        self.assertEqual(result["note"], "Read about attention")
        self.assertEqual(reopened.list_saved()["total"], 1)
        fetch.assert_called_once()

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_note_can_be_updated_and_cleared(self, fetch):
        self.library.save("1706.03762", "first")
        self.library.save("1706.03762", "second")
        self.assertEqual(self.library.list_saved(query="SECOND")["total"], 1)
        self.library.save("1706.03762", "")
        self.assertEqual(self.library.list_saved()["papers"][0]["note"], "")

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_list_filters_and_paginates_offline(self, fetch):
        self.library.save("1706.03762")
        fetch.side_effect = OSError("offline")
        self.assertEqual(self.library.list_saved(query="vaswani")["total"], 1)
        self.assertEqual(self.library.list_saved(offset=1)["papers"], [])
        self.assertEqual(self.library.list_saved(query="%_'")["total"], 0)

    def test_rejects_invalid_arguments_before_network(self):
        for args in ({"query": ""}, {"query": "x", "limit": True}, {"query": "x", "limit": 11}, {"query": "x", "start": -1}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.library.search(**args)
        with self.assertRaises(ValueError):
            self.library.save("1706.03762", "x" * 5001)

    @patch("library.fetch_papers", return_value=[])
    def test_missing_paper_is_not_saved(self, fetch):
        with self.assertRaises(ValueError):
            self.library.save("1706.03762")
        self.assertEqual(self.library.list_saved()["total"], 0)

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_wrong_paper_is_not_saved(self, fetch):
        with self.assertRaises(ValueError):
            self.library.save("2301.00001")
        self.assertEqual(self.library.list_saved()["total"], 0)

    def test_api_error_is_not_an_empty_success(self):
        with self.assertRaises(ValueError):
            parse_feed(b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/api/errors#bad</id><summary>bad query</summary></entry></feed>')
        with self.assertRaises(ValueError):
            parse_feed(b'<html>Service unavailable</html>')

    def test_old_library_defaults_to_unread_without_changing_content(self):
        self.library.directory.mkdir()
        with closing(sqlite3.connect(self.library.directory / "library.sqlite3")) as db, db:
            db.execute("CREATE TABLE papers (id TEXT PRIMARY KEY, metadata TEXT NOT NULL, note TEXT NOT NULL, saved_at TEXT NOT NULL)")
            db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)", ("1706.03762", json.dumps(PAPER), "read this weekend", "2026-12-07"))
        for _ in range(2):
            papers = Library(self.library.directory).list_saved(status="unread")["papers"]
            self.assertEqual(len(papers), 1)
            self.assertEqual(papers[0], {**PAPER, "note": "read this weekend", "saved_at": "2026-12-07", "status": "unread", "tags": [], "saved_summary": None})

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_progress_survives_reopen_and_resave_offline(self, fetch):
        self.assertEqual(self.library.save("1706.03762", "keep note")["status"], "unread")
        fetch.side_effect = OSError("offline")
        for status in ("reading", "read", "read", "unread"):
            changed = self.library.set_status("https://arxiv.org/abs/1706.03762v7", status)
            self.assertEqual(changed["paper"]["status"], status)
            reopened = Library(self.library.directory)
            self.assertEqual(reopened.save("1706.03762")["status"], status)
            papers = reopened.list_saved(status=status)["papers"]
            self.assertEqual(len(papers), 1)
            self.assertEqual(papers[0]["note"], "keep note")
        fetch.assert_called_once()

    def test_missing_paper_cannot_receive_progress(self):
        with patch("library.fetch_papers") as fetch:
            with self.assertRaisesRegex(ValueError, "not in your library"):
                self.library.set_status("1706.03762", "read")
            fetch.assert_not_called()
        self.assertEqual(self.library.list_saved()["total"], 0)

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_invalid_status_does_not_modify_saved_paper(self, fetch):
        self.library.save("1706.03762")
        self.library.set_status("1706.03762", "reading")
        for status in ("done", "", "READ", None, [], True):
            with self.subTest(status=status), self.assertRaises(ValueError):
                self.library.set_status("1706.03762", status)
        with self.assertRaises(ValueError):
            self.library.list_saved(status="done")
        self.assertEqual(self.library.list_saved()["papers"][0]["status"], "reading")

    def test_status_and_text_filter_apply_before_pagination(self):
        with closing(self.library.connect()) as db, db:
            for i in range(3):
                db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)", (f"2301.0000{i}", json.dumps({**PAPER, "arxiv_id": f"2301.0000{i}", "title": f"Paper {i}"}), "common", f"2026-12-0{i+1}"))
        self.library.set_status("2301.00002", "read")
        result = self.library.list_saved(status="unread", query="common", limit=1, offset=1)
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["papers"][0]["title"], "Paper 0")
        self.assertEqual(self.library.list_saved(status="reading")["total"], 0)
        self.assertEqual(self.library.list_saved()["total"], 3)

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_tags_add_remove_replace_and_clear_offline(self, fetch):
        self.library.save("1706.03762", "keep note")
        self.library.set_status("1706.03762", "reading")
        fetch.side_effect = OSError("offline")
        self.library.update_tags("1706.03762", ["AI  agents", "RAG"])
        result = self.library.update_tags("https://arxiv.org/pdf/1706.03762v7", ["ai agents", "Café memory"])
        self.assertEqual(result["tags"], ["AI agents", "Café memory", "RAG"])
        self.library.update_tags("1706.03762", ["rag", "absent"], "remove")
        reopened = Library(self.library.directory)
        paper = reopened.list_saved()["papers"][0]
        self.assertEqual(paper["tags"], ["AI agents", "Café memory"])
        self.assertEqual(paper["note"], "keep note")
        self.assertEqual(paper["status"], "reading")
        self.assertEqual(reopened.save("1706.03762")["tags"], paper["tags"])
        self.assertEqual(reopened.set_status("1706.03762", "read")["paper"]["tags"], paper["tags"])
        self.assertEqual(reopened.update_tags("1706.03762", ["New"], "replace")["tags"], ["New"])
        self.assertEqual(reopened.update_tags("1706.03762", [], "replace")["tags"], [])
        fetch.assert_called_once()

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_unicode_tag_normalization_and_combined_filters(self, fetch):
        import unicodedata
        self.library.save("1706.03762", "read this weekend")
        self.library.update_tags("1706.03762", ["Café memory", unicodedata.normalize("NFD", "Café memory")])
        self.assertEqual(self.library.list_saved(tag="  CAFÉ  MEMORY ", status="unread", query="weekend")["total"], 1)
        self.assertEqual(self.library.list_saved(tag="memory")["total"], 0)
        self.assertEqual(self.library.list_saved(tag="Café memory", status="read")["total"], 0)
        self.assertEqual(self.library.list_saved(tag="Café memory", offset=1)["papers"], [])
        self.assertEqual(self.library.list_saved()["papers"][0]["tags"], ["Café memory"])

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_invalid_and_excess_tags_leave_existing_tags_unchanged(self, fetch):
        self.library.save("1706.03762")
        expected = self.library.update_tags("1706.03762", [f"tag{i}" for i in range(20)])["tags"]
        for tags in (["overflow"], [""], ["x" * 51], [None], "RAG", ["\x00bad"]):
            with self.subTest(tags=tags), self.assertRaises(ValueError):
                self.library.update_tags("1706.03762", tags)
            self.assertEqual(self.library.list_saved()["papers"][0]["tags"], expected)
        with self.assertRaises(ValueError):
            self.library.update_tags("1706.03762", ["x"], "invalid")
        self.assertEqual(self.library.update_tags("1706.03762", ["TAG0"])["tags"], expected)

    def test_cannot_tag_missing_paper(self):
        with self.assertRaisesRegex(ValueError, "not in your library"):
            self.library.update_tags("1706.03762", ["RAG"])
        self.assertEqual(self.library.list_saved()["total"], 0)

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_export_preserves_unicode_content_links_and_escapes_markup(self, fetch):
        self.library.save("1706.03762", "read this weekend\n<script>alert(1)</script>\n![tracking](https://example.com)")
        self.library.update_tags("1706.03762", ["Café memory", "AI agents"])
        self.library.set_status("1706.03762", "reading")
        fetch.side_effect = OSError("offline")
        exported = self.library.export_markdown()
        path = Path(exported["path"])
        content = path.read_text(encoding="utf-8")
        self.assertEqual(exported["count"], 1)
        self.assertEqual(path.parent, (self.library.directory / "exports").resolve())
        for text in (PAPER["title"], "Ashish Vaswani", "read this weekend", "Café memory", "Reading", "https://arxiv.org/abs/1706.03762v7", "Original arXiv abstract"):
            self.assertIn(text, content)
        self.assertNotIn("<script>", content)
        self.assertNotIn("![tracking]", content)
        second = self.library.export_markdown(include_abstracts=False)
        self.assertNotEqual(second["path"], str(path))
        self.assertEqual(path.read_text(encoding="utf-8"), content)
        self.assertNotIn("Original arXiv abstract", Path(second["path"]).read_text(encoding="utf-8"))

    def test_export_includes_more_than_one_page_and_filters(self):
        with closing(self.library.connect()) as db, db:
            for i in range(105):
                identifier = f"2301.{i:05d}"
                db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)", (identifier, json.dumps({**PAPER, "arxiv_id": identifier, "title": f"Paper {i}"}), "note", "2026-12-07"))
        self.library.update_tags("2301.00002", ["Selected"])
        self.library.set_status("2301.00002", "read")
        whole = self.library.export_markdown()
        self.assertEqual(whole["count"], 105)
        self.assertEqual(Path(whole["path"]).read_text(encoding="utf-8").count("\n## "), 105)
        filtered = self.library.export_markdown(query="Paper 2", status="read", tag="SELECTED")
        self.assertEqual(filtered["count"], 1)
        self.assertIn("## Paper 2\n", Path(filtered["path"]).read_text(encoding="utf-8"))
        self.assertEqual(self.library.list_saved()["total"], 105)

    def test_empty_export_and_invalid_filters(self):
        result = self.library.export_markdown(tag="missing")
        self.assertEqual(result["count"], 0)
        self.assertIn("No matching papers", Path(result["path"]).read_text(encoding="utf-8"))
        for args in ({"status": "bad"}, {"tag": ""}, {"include_abstracts": "false"}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.library.export_markdown(**args)
        self.assertEqual(len(list((self.library.directory / "exports").glob("*.md"))), 1)

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_summary_survives_reopen_and_other_updates_offline(self, fetch):
        self.library.save("1706.03762", "keep note")
        self.library.update_tags("1706.03762", ["NLP"])
        self.library.set_status("1706.03762", "reading")
        before = self.library.list_saved()["papers"][0]
        fetch.side_effect = OSError("offline")
        source = self.library.prepare_summary("https://arxiv.org/pdf/1706.03762v7")
        self.assertEqual(source["abstract"], PAPER["summary"])
        self.assertEqual(source["arxiv_id"], "1706.03762v7")
        self.assertIsNone(source["saved_summary"])
        result = self.library.save_summary("1706.03762", "Transformer for language processing.", source["source_hash"])
        self.assertTrue(result["saved"])
        self.assertFalse(result["unchanged"])
        reopened = Library(self.library.directory)
        paper = reopened.list_saved()["papers"][0]
        self.assertEqual({**paper, "saved_summary": None}, before)
        self.assertEqual(paper["saved_summary"], result["saved_summary"])
        self.assertEqual(paper["saved_summary"]["source_type"], "arxiv_abstract")
        self.assertEqual(paper["saved_summary"]["source_url"], PAPER["url"])
        reopened.save("1706.03762", "new note")
        reopened.set_status("1706.03762", "read")
        reopened.update_tags("1706.03762", ["LLM"])
        self.assertEqual(reopened.prepare_summary("1706.03762")["saved_summary"], result["saved_summary"])
        self.assertEqual(reopened.list_saved(query="processing", tag="NLP", status="read")["total"], 1)
        fetch.assert_called_once()

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_summary_replaces_and_identical_retry_keeps_timestamp(self, fetch):
        self.library.save("1706.03762")
        source = self.library.prepare_summary("1706.03762")
        first = self.library.save_summary("1706.03762", "First draft", source["source_hash"])
        same = self.library.save_summary("1706.03762", " First draft ", source["source_hash"])
        self.assertTrue(same["unchanged"])
        self.assertEqual(first["saved_summary"], same["saved_summary"])
        second = self.library.save_summary("1706.03762", "Revised draft", source["source_hash"])
        self.assertFalse(second["unchanged"])
        self.assertEqual(self.library.list_saved()["papers"][0]["saved_summary"]["text"], "Revised draft")
        self.assertEqual(self.library.list_saved(query="First draft")["total"], 0)

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_invalid_summary_or_source_does_not_replace_previous(self, fetch):
        self.library.save("1706.03762")
        fingerprint = self.library.prepare_summary("1706.03762")["source_hash"]
        original = self.library.save_summary("1706.03762", "Saved", fingerprint)["saved_summary"]
        for summary, source in [("", fingerprint), ("  ", fingerprint), (None, fingerprint), ("x" * 15001, fingerprint), ("New", "0" * 64), ("New", None), ("New", "bad")]:
            with self.subTest(summary=str(summary)[:20], source=source), self.assertRaises(ValueError):
                self.library.save_summary("1706.03762", summary, source)
        self.assertEqual(self.library.prepare_summary("1706.03762")["saved_summary"], original)

    def test_missing_paper_and_missing_abstract_cannot_be_summarized(self):
        with patch("library.fetch_papers") as fetch:
            with self.assertRaisesRegex(ValueError, "not in your library"):
                self.library.prepare_summary("1706.03762")
            with self.assertRaisesRegex(ValueError, "not in your library"):
                self.library.save_summary("1706.03762", "text", "0" * 64)
            with closing(self.library.connect()) as db, db:
                db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)", ("1706.03762", json.dumps({**PAPER, "summary": " "}), "", "date"))
            with self.assertRaisesRegex(ValueError, "abstract cannot be empty"):
                self.library.prepare_summary("1706.03762")
            with self.assertRaises(ValueError):
                self.library.save_summary("1706.03762", "text", "0" * 64)
            fetch.assert_not_called()
        self.assertIsNone(self.library.list_saved()["papers"][0]["saved_summary"])

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_summary_source_rejects_another_paper_or_changed_abstract(self, fetch):
        self.library.save("1706.03762")
        fingerprint = self.library.prepare_summary("1706.03762")["source_hash"]
        with closing(self.library.connect()) as db, db:
            db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)", ("2301.00001", json.dumps({**PAPER, "arxiv_id": "2301.00001"}), "", "date"))
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.library.save_summary("2301.00001", "wrong paper", fingerprint)
        with closing(self.library.connect()) as db, db:
            db.execute("UPDATE papers SET metadata = ? WHERE id = ?", (json.dumps({**PAPER, "summary": "Changed source"}), "1706.03762"))
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.library.save_summary("1706.03762", "stale source", fingerprint)

    @patch("library.fetch_papers", return_value=[PAPER])
    def test_export_contains_summary_and_provenance_without_original_abstract(self, fetch):
        self.library.save("1706.03762")
        fingerprint = self.library.prepare_summary("1706.03762")["source_hash"]
        self.library.save_summary("1706.03762", "Key idea: Transformer\n<script>bad</script>\n![tracking](https://example.com)", fingerprint)
        exported = self.library.export_markdown(include_abstracts=False)
        content = Path(exported["path"]).read_text(encoding="utf-8")
        for value in ("Saved summary (AI, based on abstract)", "Key idea: Transformer", "https://arxiv.org/abs/1706.03762v7", "Updated:"):
            self.assertIn(value, content)
        for value in ("<script>", "![tracking]", "Original arXiv abstract"):
            self.assertNotIn(value, content)


if __name__ == "__main__":
    unittest.main()
