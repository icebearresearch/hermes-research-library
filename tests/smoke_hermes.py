"""Real Hermes discovery + registry dispatch, with optional live arXiv requests."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sqlite3
from contextlib import closing, contextmanager
import sys
import tempfile


@contextmanager
def disposable_profile(profiles):
    with tempfile.TemporaryDirectory(prefix="research-library-smoke-", dir=profiles) as folder:
        try:
            yield folder
        finally:
            path = Path(folder).resolve()
            assert path.parent == profiles.resolve() and path.name.startswith("research-library-smoke-")
            if (path / "config.yaml").exists():
                # A running Hermes gateway can hold this profile's files open.
                # Let Hermes release only this test profile before filesystem cleanup.
                env = dict(os.environ, HERMES_HOME=str(profiles.parent), PYTHONUTF8="1")
                subprocess.run([sys.executable, "-m", "hermes_cli.main", "profile", "delete", path.name, "--yes"],
                               env=env, check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    source = Path(__file__).resolve().parents[1]
    import hermes_cli
    # Match the CLI bootstrap when an editable Hermes install gained new modules.
    hermes_root = str(Path(hermes_cli.__file__).resolve().parents[1])
    if hermes_root not in sys.path:
        sys.path.insert(0, hermes_root)
    unscoped_env = dict(os.environ)
    unscoped_env.pop("HERMES_HOME", None)
    unscoped = subprocess.run([sys.executable, str(source / "install_local.py")],
                             env=unscoped_env, capture_output=True, text=True)
    assert unscoped.returncode != 0 and "Specify --home or set HERMES_HOME" in unscoped.stderr
    from hermes_constants import get_default_hermes_root
    profiles = get_default_hermes_root() / "profiles"
    profiles.mkdir(parents=True, exist_ok=True)
    # Keep PM environments outside the disposable profile: their native modules
    # may be shared with the interpreter running this test on Windows.
    with disposable_profile(profiles) as folder:
        os.environ["HERMES_HOME"] = folder
        os.environ.pop("HERMES_SAFE_MODE", None)
        for _ in range(2):
            subprocess.run([sys.executable, str(source / "install_local.py"), "--home", folder], check=True)
        database = Path(folder) / "plugin-data" / "research-library" / "library.sqlite3"
        database.parent.mkdir(parents=True)
        legacy = {"arxiv_id": "hep-th/9901001", "title": "Legacy saved paper", "authors": [], "summary": "A study of theoretical physics."}
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("CREATE TABLE papers (id TEXT PRIMARY KEY, metadata TEXT NOT NULL, note TEXT NOT NULL, saved_at TEXT NOT NULL)")
            db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)", ("hep-th/9901001", json.dumps(legacy), "Legacy note", "2026-12-01"))
        installed_readme = Path(folder) / "plugins" / "research-library" / "README.md"
        installed_readme.write_text("Previous plugin documentation", encoding="utf-8")
        refused = subprocess.run([sys.executable, str(source / "install_local.py"), "--home", folder], capture_output=True)
        assert refused.returncode != 0, "Changed plugin must require --upgrade"
        subprocess.run([sys.executable, str(source / "install_local.py"), "--home", folder, "--upgrade"], check=True)
        backups = list((Path(folder) / "plugin-backups" / "research-library").iterdir())
        assert len(backups) == 1
        assert (backups[0] / "README.md").read_text() == "Previous plugin documentation"
        with closing(sqlite3.connect(backups[0] / "library.sqlite3")) as db:
            assert db.execute("SELECT note FROM papers").fetchone()[0] == "Legacy note"
        from hermes_cli.plugins import PluginManager
        from tools.registry import registry
        manager = PluginManager()
        manager.discover_and_load()
        expected = {"research_search", "research_search_library", "research_save", "research_list", "research_set_status", "research_update_tags", "research_export_markdown", "research_prepare_summary", "research_save_summary", "research_read_pdf", "research_ask_paper", "research_read_pdf_page", "research_compare_papers", "research_export_comparison"}
        expected.update({"research_import_pdf", "research_import_folder", "research_update_metadata"})
        assert expected <= set(registry.get_all_tool_names()), "Plugin failed discovery"

        def call(name, arguments):
            result = json.loads(registry.dispatch(name, arguments))
            assert "error" not in result, result
            return result

        old = call("research_list", {"status": "unread"})
        assert old["total"] == 1 and old["papers"][0]["note"] == "Legacy note"
        changed = call("research_set_status", {"arxiv_id": "hep-th/9901001", "status": "reading"})
        assert changed["paper"]["status"] == "reading"
        assert call("research_list", {"status": "unread"})["total"] == 0
        assert call("research_list", {"status": "reading"})["total"] == 1
        tagged = call("research_update_tags", {"arxiv_id": "hep-th/9901001", "tags": ["CafÃ© memory", "AI agents"]})
        assert tagged["tags"] == ["AI agents", "CafÃ© memory"]
        assert call("research_list", {"tag": "cafÃ© memory", "status": "reading"})["total"] == 1
        prepared = call("research_prepare_summary", {"arxiv_id": "hep-th/9901001"})
        assert prepared["abstract"] == legacy["summary"] and prepared["saved_summary"] is None
        summary = call("research_save_summary", {"arxiv_id": "hep-th/9901001", "summary": "A study of theoretical physics.", "source_hash": prepared["source_hash"]})
        listed = call("research_list", {"query": "physics"})
        assert listed["total"] == 1 and listed["papers"][0]["saved_summary"] == summary["saved_summary"]
        wrong_source = json.loads(registry.dispatch("research_save_summary", {"arxiv_id": "hep-th/9901001", "summary": "invalid", "source_hash": "0" * 64}))
        assert wrong_source.get("success") is False, wrong_source
        export = call("research_export_markdown", {"tag": "AI agents", "include_abstracts": False})
        assert export["count"] == 1
        content = Path(export["path"]).read_text(encoding="utf-8")
        assert "Legacy note" in content and "CafÃ© memory" in content and "Reading" in content
        assert "A study of theoretical physics" in content and "AI, based on abstract" in content
        invalid = json.loads(registry.dispatch("research_search", {"query": "x", "limit": -1}))
        assert invalid.get("success") is False, invalid
        from test_pdf import sample_pdf
        from pdf_reader import extract_pdf, make_source
        data = sample_pdf()
        pdf_source = make_source("hep-th/9901001", data, extract_pdf(data))
        pdf_path = database.parent / "fixture.pdf"
        pdf_path.write_bytes(data)
        pdf_source["pdf_path"] = str(pdf_path)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("INSERT INTO pdf_sources VALUES (?, ?)", ("hep-th/9901001", json.dumps(pdf_source)))
        prepared = call("research_prepare_summary", {"arxiv_id": "hep-th/9901001", "source_type": "arxiv_pdf"})
        save_args = {"arxiv_id": "hep-th/9901001", "summary": "Full-text summary, pages 1-8.", "source_hash": prepared["source_hash"], "source_type": "arxiv_pdf", "read_id": prepared["read_id"]}
        assert json.loads(registry.dispatch("research_save_summary", save_args)).get("success") is False
        for index in prepared["remaining_chunks"]:
            chunk = call("research_read_pdf", {"arxiv_id": "hep-th/9901001", "read_id": prepared["read_id"], "chunk_index": index})
        assert chunk["can_save_full_text_summary"]
        call("research_save_summary", save_args)
        assert call("research_list", {})["papers"][0]["saved_summary"]["source_type"] == "arxiv_pdf"
        export = call("research_export_markdown", {"include_abstracts": False})
        assert "full PDF text" in Path(export["path"]).read_text(encoding="utf-8")
        before_qa = call("research_list", {})
        evidence = call("research_ask_paper", {"arxiv_id": "hep-th/9901001", "question": "What are the memory results?", "search_query": "memory accuracy"})
        assert evidence["matches_found"] and evidence["passages"][0]["page"] >= 1
        page_number = evidence["passages"][0]["page"]
        page = call("research_read_pdf_page", {"arxiv_id": "hep-th/9901001", "page": page_number})
        assert page["page_url"] == f"https://arxiv.org/pdf/hep-th/9901001#page={page_number}"
        assert "memory accuracy" in page["text"] and page["page_text_complete"]
        empty = call("research_ask_paper", {"arxiv_id": "hep-th/9901001", "question": "Electricity kilowatt consumption?"})
        assert empty["passages"] == [] and not empty["matches_found"]
        assert call("research_list", {}) == before_qa
        print("PASS: backup, legacy data, PDF reading, Q&A evidence/page citations, provenance and Markdown export")
        if args.live:
            search = call("research_search", {"query": 'ti:"Attention Is All You Need"', "limit": 3})
            assert search["papers"], search
            paper = search["papers"][0]
            saved = call("research_save", {"arxiv_id": paper["arxiv_id"], "note": "Live smoke test"})
            duplicate = call("research_save", {"arxiv_id": paper["arxiv_id"]})
            listed = call("research_list", {})
            assert saved["saved"] and duplicate["already_saved"] and listed["total"] == 2
            assert listed["papers"][0]["note"] == "Live smoke test"
            assert saved["status"] == "unread"
            call("research_set_status", {"arxiv_id": paper["arxiv_id"], "status": "read"})
            assert call("research_list", {"status": "read"})["total"] == 1
            print("PASS: live arXiv search -> save -> duplicate -> list:", paper["title"])

        # Synthetic second paper keeps the comparison smoke test deterministic.
        second_id = "2301.00001v2"
        second_paper = {**legacy, "arxiv_id": second_id, "title": "Comparison fixture"}
        second_source = make_source(second_id, data, extract_pdf(data))
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("INSERT INTO papers VALUES (?, ?, ?, ?)",
                       ("2301.00001", json.dumps(second_paper), "Keep note", "2026-12-07"))
            db.execute("INSERT INTO pdf_sources VALUES (?, ?)", ("2301.00001", json.dumps(second_source)))
        before_comparison = call("research_list", {})
        searched = call("research_search_library", {"query": "memory accuracy", "scope": "pdf", "match": "all", "limit": 20})
        assert {hit["arxiv_id"] for hit in searched["results"]} == {"hep-th/9901001", second_id}
        assert searched["coverage"]["pdfs_searched"] == 2
        for hit in searched["results"]:
            assert hit["page_url"] == f"https://arxiv.org/pdf/{hit['arxiv_id']}#page={hit['page']}"
            verified = call("research_read_pdf_page", {"arxiv_id": hit["arxiv_id"], "page": hit["page"]})
            assert hit["text"] == verified["text"][hit["start"]:hit["end"]]
        notes = call("research_search_library", {"query": "legacy", "scope": "notes"})
        assert notes["results"][0]["citation"] is None
        filtered = call("research_search_library", {"query": "memory", "scope": "pdf", "tag": "AI agents", "status": "reading"})
        assert filtered["coverage"]["papers_considered"] == 1
        assert call("research_list", {}) == before_comparison
        invalid_search = json.loads(registry.dispatch("research_search_library", {"query": "memory", "scope": "web"}))
        assert invalid_search.get("success") is False
        compared = call("research_compare_papers", {
            "arxiv_ids": ["hep-th/9901001", second_id],
            "criteria": [{"label": "Evaluation", "search_query": "memory accuracy"}],
        })
        cells = []
        for paper in compared["papers"]:
            passage = paper["criteria"][0]["passages"][0]
            page = call("research_read_pdf_page", {"arxiv_id": paper["arxiv_id"], "page": passage["page"]})
            cells.append({"arxiv_id": paper["arxiv_id"], "text": f"Reports memory accuracy in the test fixture. [[p:{page['page']}]]",
                          "evidence": [{"page": page["page"], "quote": page["text"][:100]}]})
        exported = call("research_export_comparison", {
            "comparison_id": compared["comparison_id"], "rows": [{"criterion": "Evaluation", "cells": cells}],
        })
        content = Path(exported["path"]).read_text(encoding="utf-8")
        assert content == exported["markdown"] and exported["unsupported_cells"] == 0
        assert "| Criterion |" in content and "## Evidence excerpts" in content
        assert "[[p:" not in content
        for cell in cells:
            assert f"https://arxiv.org/pdf/{cell['arxiv_id']}#page=" in content
        cells[0]["evidence"][0]["quote"] = "This invented quotation must be rejected by the exporter."
        rejected = json.loads(registry.dispatch("research_export_comparison", {
            "comparison_id": compared["comparison_id"], "rows": [{"criterion": "Evaluation", "cells": cells}],
        }))
        assert rejected.get("success") is False, rejected
        assert call("research_list", {}) == before_comparison
        print("PASS: library-wide search and page verification; multi-paper cited Markdown; fabricated quote rejected")

        originals = Path(folder) / "import-fixtures"
        originals.mkdir()
        local_file = originals / "Local paper.pdf"
        local_bytes = sample_pdf(2)
        local_file.write_bytes(local_bytes)
        imported = call("research_import_pdf", {"path": str(local_file), "title": "Local fixture", "authors": ["Example Author"], "note": "Keep local note"})
        identifier = imported["document_id"]
        assert imported["imported"] and identifier.startswith("local:")
        assert local_file.read_bytes() == local_bytes
        (originals / "copy.PDF").write_bytes(local_bytes)
        (originals / "invalid.pdf").write_bytes(b"not a PDF")
        batch = call("research_import_folder", {"path": str(originals)})
        assert batch["duplicate_count"] == 2 and batch["failed_count"] == 1
        changed = call("research_update_metadata", {"document_id": identifier, "title": "Corrected local fixture", "authors": []})
        assert changed["updated"] and changed["paper"]["authors"] == []
        call("research_update_tags", {"arxiv_id": identifier, "tags": ["Local fixture"]})
        call("research_set_status", {"arxiv_id": identifier, "status": "reading"})
        hits = call("research_search_library", {"query": "memory accuracy", "scope": "pdf", "tag": "Local fixture"})
        assert hits["results"] and all(hit["document_origin"] == "local_pdf" for hit in hits["results"])
        evidence = call("research_ask_paper", {"arxiv_id": identifier, "question": "memory accuracy"})
        page = call("research_read_pdf_page", {"arxiv_id": identifier, "page": evidence["passages"][0]["page"]})
        assert page["source_type"] == "local_pdf" and "arxiv.org" not in page["citation"]
        prepared = call("research_prepare_summary", {"arxiv_id": identifier})
        for index in prepared["remaining_chunks"]:
            call("research_read_pdf", {"arxiv_id": identifier, "read_id": prepared["read_id"], "chunk_index": index})
        saved = call("research_save_summary", {"arxiv_id": identifier, "summary": "Synthetic local PDF summary.", "source_type": "local_pdf", "source_hash": prepared["source_hash"], "read_id": prepared["read_id"]})
        assert saved["saved_summary"]["source_type"] == "local_pdf"
        exported = call("research_export_markdown", {"tag": "Local fixture"})
        content = Path(exported["path"]).read_text(encoding="utf-8")
        assert "Local document" in content and "arxiv.org" not in content and "Synthetic local PDF summary" in content
        selected = call("research_compare_papers", {"arxiv_ids": [identifier, second_id], "criteria": [{"label": "Results", "search_query": "memory accuracy"}]})
        cells = []
        for paper in selected["papers"]:
            hit = paper["criteria"][0]["passages"][0]
            cells.append({"arxiv_id": paper["arxiv_id"], "text": f"Reports synthetic results. [[p:{hit['page']}]]", "evidence": [{"page": hit["page"], "quote": hit["text"][:100]}]})
        comparison = call("research_export_comparison", {"comparison_id": selected["comparison_id"], "rows": [{"criterion": "Results", "cells": cells}]})
        assert "arxiv.org/pdf/local:" not in comparison["markdown"] and "[p. " in comparison["markdown"]
        local_file.unlink()
        assert call("research_read_pdf_page", {"arxiv_id": identifier, "page": 1})["text"]
        print("PASS: seventeen registered tools; local file/folder imports, duplicates, metadata editing, PDF Q&A/search/summary, mixed comparison and local citations")


if __name__ == "__main__":
    main()
