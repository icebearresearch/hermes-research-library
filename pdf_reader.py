"""Bounded arXiv PDF download and text extraction in a separate process."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


MAX_PDF_BYTES = 25 * 1024 * 1024
MAX_PAGES = 200
MAX_TEXT = 1_000_000
CHUNK_SIZE = 18000
PDF_LIMITATION = "Extracted PDF text only; no OCR or visual interpretation. Figures, tables, formulas and reading order may be incomplete. Cite PDF page numbers and do not invent missing details."


class ArxivRedirects(HTTPRedirectHandler):
    def __init__(self, identifier):
        self.identifier = identifier

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlparse(newurl)
        if (url.scheme != "https" or url.netloc not in ("arxiv.org", "www.arxiv.org", "export.arxiv.org")
                or url.path not in ("/pdf/" + self.identifier, "/pdf/" + self.identifier + ".pdf")
                or url.query or url.fragment):
            raise ValueError("arXiv redirected outside the requested PDF. Download stopped.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_pdf(identifier):
    request = Request("https://arxiv.org/pdf/" + identifier,
                      headers={"User-Agent": "HermesResearchLibrary/0.6.1", "Accept": "application/pdf"})
    started = time.monotonic()
    with build_opener(ArxivRedirects(identifier)).open(request, timeout=30) as response:
        data = bytearray()
        while True:
            block = response.read(min(65536, MAX_PDF_BYTES + 1 - len(data)))
            if not block:
                break
            data.extend(block)
            if len(data) > MAX_PDF_BYTES:
                raise ValueError("PDF exceeds the 25 MiB download limit.")
            if time.monotonic() - started > 60:
                raise ValueError("PDF download exceeded 60 seconds. Retry later.")
    if not data.startswith(b"%PDF-"):
        raise ValueError("arXiv did not return a PDF. No full-text source was saved.")
    return bytes(data)


def extract_document(data):
    import pymupdf

    if len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF-"):
        raise ValueError("Invalid or oversized PDF.")
    with pymupdf.open(stream=data, filetype="pdf") as document:
        if document.needs_pass:
            raise ValueError("Password-protected PDFs are not supported.")
        if not 1 <= len(document) <= MAX_PAGES:
            raise ValueError("PDF must contain between 1 and 200 pages.")
        pages, low_text_pages, total = [], [], 0
        for number, page in enumerate(document, 1):
            # Geometric line sorting interleaves columns in common arXiv layouts.
            text = page.get_text("text", sort=False).replace("\x00", "")
            total += len(text)
            if total > MAX_TEXT:
                raise ValueError("PDF text exceeds 1,000,000 characters; nothing was truncated or saved.")
            if sum(c.isalnum() for c in text) < 40 or text.count("\ufffd") > max(5, len(text) // 100):
                low_text_pages.append(number)
            pages.append({"page": number, "text": text})
        if not any(sum(c.isalnum() for c in p["text"]) >= 40 for p in pages):
            raise ValueError("No usable text in this PDF. Scanned PDFs need OCR, which is not supported yet.")
    return {"pages": pages, "page_count": len(pages), "low_text_pages": low_text_pages,
            "extractor": "PyMuPDF " + pymupdf.VersionBind + " / content-stream-v1", "limitations": PDF_LIMITATION}


def extract_pdf(data):
    try:
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(Path(__file__).resolve())],
            input=data, capture_output=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("PDF extraction exceeded 60 seconds. The existing summary was preserved.") from exc
    try:
        parsed = json.loads(result.stdout)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("PDF reader failed. Check that PyMuPDF is installed; the existing summary was preserved.") from exc
    if result.returncode or "error" in parsed:
        raise ValueError(parsed.get("error", "PDF extraction failed."))
    return parsed


def make_source(identifier, data, extracted):
    chunks, current, size = [], [], 0
    for page in extracted["pages"]:
        text = page["text"]
        for offset in range(0, max(1, len(text)), CHUNK_SIZE):
            part = text[offset:offset + CHUNK_SIZE]
            if current and size + len(part) > CHUNK_SIZE:
                chunks.append(current)
                current, size = [], 0
            current.append({"page": page["page"], "text": part})
            size += len(part)
    if current:
        chunks.append(current)
    digest = sha256(data).hexdigest()
    fingerprint = sha256(json.dumps([identifier, digest, extracted], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    return {"arxiv_id": identifier, "source_type": "arxiv_pdf", "source_url": "https://arxiv.org/pdf/" + identifier,
            "source_hash": fingerprint, "pdf_sha256": digest, "chunks": chunks,
            "page_count": extracted["page_count"], "low_text_pages": extracted["low_text_pages"],
            "extractor": extracted["extractor"], "limitations": extracted["limitations"]}


if __name__ == "__main__":
    try:
        print(json.dumps(extract_document(sys.stdin.buffer.read(MAX_PDF_BYTES + 1)), ensure_ascii=False))
    except ImportError:
        print(json.dumps({"error": "PDF support requires PyMuPDF. Run hermes plugins enable research-library to prepare its declared dependency, then restart Hermes."}))
        sys.exit(1)
    except Exception as exc:
        message = str(exc) if isinstance(exc, ValueError) else "Invalid or unreadable PDF; no full-text source was saved."
        print(json.dumps({"error": message}))
        sys.exit(1)
