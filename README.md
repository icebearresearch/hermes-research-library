# Research Library

A Hermes Agent plugin for finding arXiv papers, organizing a local reading library,
reading PDFs, saving AI summaries, and answering questions with PDF page citations.

## Requirements

- Python 3.11 or later, within the versions supported by your Hermes installation.
- Hermes Agent with the plugin API; compatibility target: Hermes 0.17.0.
- PyMuPDF for PDF reading and question answering.
- A model configured in Hermes to generate summaries and answers. The plugin uses
  that model and requires no separate model API key or arXiv API key.

## Install

Extract `research-library-0.6.0.zip` and open the `research-library` directory.
Use the Python interpreter from **the environment that runs Hermes**:

```sh
python -m pip install -r requirements-pdf.txt
python install_local.py
```

The installer copies the plugin into the active Hermes profile and enables it.
Restart Hermes and start a new chat. To choose a different profile directory:

```sh
python install_local.py --home /path/to/hermes-profile
```

On Windows, pass a quoted Windows path to `--home`. If Hermes is not importable,
activate its Python environment or use its Python executable directly.

Metadata, notes, tags, and abstract summaries work without PyMuPDF. PDF operations
return an installation message if the dependency is missing. Dependencies are
installed separately; the release archive contains no third-party packages.

## Use

Ask Hermes in a new chat:

- "Find five arXiv papers about retrieval-augmented generation."
- "Save the second paper with the note: read the methods this weekend."
- "Tag this paper with RAG and mark it as reading."
- "Read the full PDF of MemGPT, summarize it with page references, and save the summary."
- "What accuracy does MemGPT report for GPT-4? Answer with PDF page citations."
- "Show my unread papers tagged RAG and export them to Markdown."

Hermes resolves titles against the saved library. Scientific keywords in the
paper's language work best for search. Answers can use the language you request;
tool messages, export headings, and citation labels are in English.

## Tools

| Tool | Purpose |
| --- | --- |
| `research_search` | Search arXiv metadata and abstracts, up to 10 results per call. |
| `research_save` | Save verified metadata and an optional note; new papers start unread. |
| `research_list` | List saved papers; filter by text, reading status, and an exact tag. |
| `research_set_status` | Set `unread`, `reading`, or `read`. |
| `research_update_tags` | Add, remove, or replace tags; up to 20 tags per paper. |
| `research_prepare_summary` | Read the saved abstract, or prepare a PDF and return its first text chunk. |
| `research_read_pdf` | Read remaining PDF chunks before saving a full-text summary. |
| `research_save_summary` | Store the model's summary with source version, fingerprint, and timestamp. |
| `research_ask_paper` | Retrieve relevant PDF passages for evidence-based answers. |
| `research_read_pdf_page` | Read a specific PDF page to verify evidence and surrounding context. |
| `research_export_markdown` | Export all matching papers, notes, tags, progress, and saved summaries. |

Supported identifiers include arXiv IDs and arxiv.org abstract/PDF URLs. Re-saving a
paper preserves its first saved metadata version and existing note unless a new
note is supplied. Tags match without case sensitivity and normalize whitespace
and Unicode. Tag and status changes preserve notes and summaries.

## Summaries and question answering

For PDF summaries, Hermes calls `research_prepare_summary` with
`source_type: arxiv_pdf`, reads every remaining chunk, then saves the summary with
the returned `read_id` and `source_hash`. Incomplete readings or pages flagged as
having insufficient text prevent saving a full-text summary. The previous summary
is preserved on failure. For an abstract-only summary, use `arxiv_abstract`.

Each paper stores one summary, up to 15,000 characters. Saving a revised summary
replaces it; identical retries preserve its timestamp. The `summary` field remains
the original arXiv abstract. `saved_summary` holds the separate AI summary and
source information, or `null` when none has been saved.

Question answering retrieves passages locally with BM25 keyword ranking; no
embedding service is required. Hermes reads relevant pages and cites links such
as `[p. 5](https://arxiv.org/pdf/2310.08560v2#page=5)`. Page numbers are one-based
PDF positions and may differ from printed page labels. Empty search results do
not prove that a topic is absent: Hermes should try alternative terms or state
that the retrieved evidence is insufficient. Q&A does not change summaries or
reading progress; answers stay in the chat rather than being stored separately.

## Data and exports

Data is stored under `<Hermes home>/plugin-data/research-library/`:

- `library.sqlite3`: metadata, notes, tags, progress, summaries, and extracted text.
- `pdfs/`: downloaded PDFs named by their SHA-256 digest.
- `exports/`: uniquely named UTF-8 Markdown snapshots; existing exports are not overwritten.

Back up this directory while Hermes is stopped. PDF downloads use the saved arXiv
version and are reused offline. Metadata requests are cached for one hour.
Summary reading sessions are cleaned up after seven days when a new reading is
prepared; saved PDF text and summaries remain available.

Exports include every matching paper without a pagination limit. Set
`include_abstracts: false` to omit original abstracts while retaining saved AI
summaries. Notes and summaries are escaped as plain text in Markdown exports.

Only search terms and paper identifiers are sent to arXiv. Tool results, including
notes and extracted PDF text, are passed to your configured Hermes model. The
plugin does not configure accounts, send messages, or run scheduled jobs.

## Limits

- arXiv only; no arbitrary URLs or local PDF paths.
- PDF text extraction only: no OCR or visual interpretation of figures.
  Tables, formulas, and reading order may be imperfect even when text is present.
- Per PDF: 25 MiB, 200 pages, and 1,000,000 extracted characters. Extraction runs
  in a separate process with a 60-second timeout. Exceeding a limit fails rather
  than silently truncating the source.
- Summary chunks contain up to 18,000 characters. Q&A returns up to five
  1,800-character passages; page reads are paginated at 12,000 characters.
- Retrieved passages and completion tracking do not prove a model's answer is
  correct. Check the cited pages for consequential uses.

## Upgrade or remove

Stop Hermes, then run the installer from the new release:

```sh
python install_local.py --upgrade
```

Changed installations require `--upgrade`. The installer backs up existing plugin
files and the SQLite database to
`<Hermes home>/plugin-backups/research-library/<timestamp>/`. Downloaded PDFs remain
in the data directory. Restart Hermes after upgrading.

```sh
hermes plugins disable research-library
hermes plugins enable research-library
hermes plugins remove research-library
```

Disabling or removing the plugin leaves its separate data directory intact.
Delete that directory yourself only if you also want to remove the library.
For a ZIP installation, use the bundled installer for upgrades rather than
`hermes plugins update`, which expects a Git checkout.

## Development

Run tests in the Hermes Python environment with the PDF dependency installed:

```sh
python -m unittest discover -s tests -v
python tests/smoke_hermes.py
```

The smoke test creates an isolated temporary profile and calls the real Hermes
registry. Add `--live` to also test arXiv search and save with network access.
Tests do not call a language model or use your personal library.

Build a release ZIP and SHA-256 checksum with an explicit output directory:

```sh
python build_release.py --output /path/to/releases
```

The builder uses an explicit file list and includes per-file checksums. It excludes
databases, PDFs, credentials, caches, local configuration, and development reports.

Thank you to arXiv for use of its open access interoperability.

References: [arXiv API](https://info.arxiv.org/help/api/user-manual.html),
[Hermes plugins](https://hermes-agent.nousresearch.com/docs/developer-guide/plugins/),
[PyMuPDF text extraction](https://pymupdf.readthedocs.io/en/latest/recipes-text.html).
