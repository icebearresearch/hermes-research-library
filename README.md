# Research Library

A Hermes Agent plugin for finding arXiv papers, organizing a local reading library,
reading PDFs, saving AI summaries, searching across saved sources, answering
questions, and comparing papers with PDF page citations.

Version 0.8.0 adds offline library-wide search with PDF page citations, source
filters, and coverage reporting. Install the release below to use all fourteen
tools.

## Requirements

- Python 3.11 or later, within the versions supported by your Hermes installation.
- Hermes Agent 0.23.6 or later.
- PyMuPDF for PDF reading and question answering.
- A model configured in Hermes to generate summaries and answers. The plugin uses
  that model and requires no separate model API key or arXiv API key.

## Install the published release

Install through Hermes so its package manager prepares the PDF dependency:

```sh
hermes plugins install https://github.com/icebearresearch/hermes-research-library --ref v0.8.0 --enable
```

Accept the dependency prompt. Restart Hermes and start a new chat. To select a
named profile, add `-p <profile-name>` after `hermes`.

For an unattended installation, add `--yes-deps` to explicitly consent to the
declared dependency. Hermes retains its normal security checks.

Alternatively, extract `research-library-0.8.0.zip`, open the `research-library`
directory, and use the Python interpreter from **the environment that runs Hermes**:

```sh
python install_local.py --home /path/to/hermes-profile
```

The ZIP installer copies the plugin to the specified profile and invokes the
public `hermes plugins enable` command through that Python interpreter. Pass
`--home` explicitly or set `HERMES_HOME`; the installer does not infer a profile
from another account or a stored active-profile setting.

On Windows, pass a quoted Windows path to `--home`. If Hermes is not importable,
activate its Python environment or use its Python executable directly.

Metadata, notes, tags, and abstract summaries work without PyMuPDF. PDF operations
return an installation message if the dependency is missing. Dependencies are
managed by Hermes from `python_dependencies` in the manifest; the release archive
contains no third-party packages. `requirements-pdf.txt` is also provided for
standalone library tests in a separate development environment.

## Use

Ask Hermes in a new chat:

- "Find five arXiv papers about retrieval-augmented generation."
- "Save the second paper with the note: read the methods this weekend."
- "Tag this paper with RAG and mark it as reading."
- "Read the full PDF of MemGPT, summarize it with page references, and save the summary."
- "What accuracy does MemGPT report for GPT-4? Answer with PDF page citations."
- "Compare these three saved papers by method, evaluation data, results, and limitations. Cite PDF pages and export a Markdown table."
- "Show my unread papers tagged RAG and export them to Markdown."
- "Search my saved library for memory retrieval benchmarks, including PDF text, and cite the pages."
- "Find the notes and summaries where I mentioned evaluation limitations."

Hermes resolves titles against the saved library. Scientific keywords in the
paper's language work best for search. Answers can use the language you request;
tool messages, export headings, and citation labels are in English.

## Tools

| Tool | Purpose |
| --- | --- |
| `research_search` | Search arXiv metadata and abstracts, up to 10 results per call. |
| `research_search_library` | Search saved metadata, notes, summaries, and cached PDF passages with page citations and coverage reporting. |
| `research_save` | Save verified metadata and an optional note; new papers start unread. |
| `research_list` | List saved papers; filter by text, reading status, and an exact tag. |
| `research_set_status` | Set `unread`, `reading`, or `read`. |
| `research_update_tags` | Add, remove, or replace tags; up to 20 tags per paper. |
| `research_prepare_summary` | Read the saved abstract, or prepare a PDF and return its first text chunk. |
| `research_read_pdf` | Read remaining PDF chunks before saving a full-text summary. |
| `research_save_summary` | Store the model's summary with source version, fingerprint, and timestamp. |
| `research_ask_paper` | Retrieve relevant PDF passages for evidence-based answers. |
| `research_read_pdf_page` | Read a specific PDF page to verify evidence and surrounding context. |
| `research_compare_papers` | Prepare PDF evidence for comparing 2–5 saved papers across up to six criteria. |
| `research_export_comparison` | Export the model's comparison as a Markdown table with checked page/quote references. |
| `research_export_markdown` | Export all matching papers, notes, tags, progress, and saved summaries. |

Supported identifiers include arXiv IDs and arxiv.org abstract/PDF URLs. Re-saving a
paper preserves its first saved metadata version and existing note unless a new
note is supplied. Tags match without case sensitivity and normalize whitespace
and Unicode. Tag and status changes preserve notes and summaries.

## Search your library

`research_search_library` searches the local library rather than arXiv. It ranks
source passages with BM25, using the same Unicode and line-hyphenation handling
as paper Q&A. There is no embedding API, model call, network request, or separate
index to rebuild. Updated notes and summaries are searchable on the next call.

Use `scope: all` (default), `metadata`, `notes`, `summaries`, or `pdf`. Metadata
includes titles, authors, and original abstracts. Combine a scope with an exact
`tag` and a reading `status`. `match: any` ranks passages containing at least one
meaningful query term; `match: all` requires every non-stopword query term in the
same passage. Matching uses words, not literal substrings or semantic similarity.
Scientific keywords in the source language work best; queries are not translated
automatically.

Results identify the paper, source type, matched terms, and original excerpt.
PDF matches include the saved arXiv version, source fingerprint, one-based PDF
page, and a clickable page link. Notes and saved AI summaries have no generated
page citations: a page reference written inside them is not verified PDF evidence.
Hermes should read the cited PDF pages before answering factual questions.

Search only scans PDFs already downloaded and extracted by a PDF operation. The
`coverage` object reports papers considered, PDFs searched, missing or skipped
caches, and PDFs with low-text pages. Up to 20 unavailable PDF examples identify
their reason; the counts include all affected papers. Version-mismatched or
invalid caches are skipped. Non-PDF scopes do not claim PDF coverage. Prepare a
selected missing PDF with `research_prepare_summary(source_type=arxiv_pdf)` and
retry the search. A missing cache or no match must not be described as proof that
the paper lacks a topic. Empty or poorly extracted pages may need manual review.

Each call returns up to 20 passages of at most 1,800 characters. Long sources use
overlapping excerpts, so adjacent hits can overlap and one paper can have several
hits. `total_passages` counts matching excerpts, not distinct papers. Follow
`next_offset` to paginate while the library is unchanged. If
`pagination_limit_reached` is true, narrow the query or filters; offsets above
1,000 are not accepted. Search scans cached text on demand, so large libraries
take longer. It preserves notes, summaries, tags, reading status, and full-summary
reading coverage.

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

## Compare papers

Select 2–5 distinct saved papers. `research_compare_papers` uses their saved arXiv
versions and retrieves one PDF passage per paper per criterion. Its defaults are
research problem, method, data and evaluation, results, and limitations. Supply
up to six custom `criteria` objects with `label` and `search_query` to focus the
comparison; search keywords should use the papers' language.

Hermes reads relevant pages with `research_read_pdf_page`, retries weak searches
with `research_ask_paper`, and writes the comparison in your requested language.
It should distinguish author claims from its own inferences and check datasets,
splits, tasks, and evaluation protocols before comparing reported metrics.

`research_export_comparison` accepts the returned `comparison_id` and `rows` in
criterion order. Each row has `criterion` and `cells`; cells follow paper order
and contain the exact `arxiv_id`, model-written `text`, and `evidence` objects
with `page` and `quote`. Each supported cell needs 1–6 quotes of 20–800 characters
copied from its cited pages. Put `[[p:3]]` immediately after a claim in cell text
to render a clickable citation to page 3. Every marker requires matching evidence
in the same cell; raw arXiv links in cell text are rejected. The exporter renders
these links itself. Revise a comparison by calling the exporter again rather than
patching its output with a general file tool. Leave both text and evidence empty
for unsupported cells; these display as "Insufficient evidence in the reviewed
PDF text."

The exporter rejects changed sources, invalid pages, and quotes absent from their
cited page (whitespace and end-of-line word hyphenation may differ). It does not
verify that a quote supports every claim, guarantee a complete literature review,
or interpret figures. Review the evidence before relying on a comparison.
Missing retrieved evidence does not prove that a paper omits a topic.

Exports include a Markdown table, clickable versioned PDF page links, evidence
excerpts, source fingerprints, and extraction limitations. Text is escaped to
preserve table structure. Repeated exports create separate files. Comparisons
preserve individual paper notes, tags, progress, and saved summaries. Cached PDFs
work offline; a missing PDF must download successfully before preparation can
finish. Preparation records are removed after seven days when a new comparison
is prepared; exported Markdown files remain available.

## Data and exports

Data is stored under `<Hermes home>/plugin-data/research-library/`:

- `library.sqlite3`: metadata, notes, tags, progress, summaries, extracted text,
  and comparison preparation records.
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
plugin does not configure accounts, read credential stores, send messages, collect
telemetry, or run scheduled jobs. PDF extraction launches the installed Python
interpreter with a fixed worker script and no shell. The ZIP installer launches
the public Hermes CLI to enable the copied plugin; it also reads existing plugin
files and library data when creating an upgrade backup.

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

Stop Hermes before upgrading. For a Git installation pinned with `--ref`, install
the new release explicitly:

```sh
hermes plugins install https://github.com/icebearresearch/hermes-research-library --ref <new-version> --force --enable
```

For a ZIP installation, run the installer from the new release:

```sh
python install_local.py --home /path/to/hermes-profile --upgrade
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
