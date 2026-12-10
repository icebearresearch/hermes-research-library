"""Canonical source locations for arXiv papers and managed local PDFs."""

from pathlib import Path
import json
import re


LOCAL_ID = re.compile(r"local:[a-f0-9]{64}")


def is_local(identifier):
    return isinstance(identifier, str) and LOCAL_ID.fullmatch(identifier) is not None


def source_url(directory, identifier, pdf=True):
    if is_local(identifier):
        return (Path(directory).resolve() / "pdfs" / (identifier[6:] + ".pdf")).as_posix()
    return "https://arxiv.org/" + ("pdf/" if pdf else "abs/") + identifier


def markdown_link(label, target):
    # Angle brackets preserve spaces and parentheses in local paths. Escape
    # delimiters and control characters without converting the path to file://.
    if not target.startswith("https://"):
        suffix = re.search(r"#page=\d+$", target)
        fragment = suffix[0] if suffix else ""
        target = target[:suffix.start()] if suffix else target
        for char, escaped in (("%", "%25"), ("#", "%23"), ("?", "%3F"), ("<", "%3C"), (">", "%3E"), ("\n", "%0A"), ("\r", "%0D")):
            target = target.replace(char, escaped)
        return f"[{label}](<{target}{fragment}>)"
    return f"[{label}]({target})"


def page_reference(source, page):
    target = source["source_url"] + f"#page={page}"
    return {"page_url": target, "citation": markdown_link(f"p. {page}", target)}


def cached_source(payload, identifier):
    if payload is None:
        return None, "not_cached"
    try:
        source = json.loads(payload)
        if not isinstance(source, dict):
            return None, "invalid_cache"
        if source.get("arxiv_id") != identifier:
            return None, "version_mismatch"
        if (not re.fullmatch(r"[a-f0-9]{64}", str(source.get("source_hash", "")))
                or type(source.get("page_count")) is not int or not 1 <= source["page_count"] <= 200
                or not isinstance(source.get("chunks"), list) or not source["chunks"]):
            return None, "invalid_cache"
        size = 0
        seen_pages = set()
        for chunk in source["chunks"]:
            if not isinstance(chunk, list):
                return None, "invalid_cache"
            for part in chunk:
                if (not isinstance(part, dict) or type(part.get("page")) is not int
                        or not 1 <= part["page"] <= source["page_count"]
                        or not isinstance(part.get("text"), str)):
                    return None, "invalid_cache"
                size += len(part["text"])
                seen_pages.add(part["page"])
        if size > 1000000 or seen_pages != set(range(1, source["page_count"] + 1)):
            return None, "invalid_cache"
        low_text_pages = source.get("low_text_pages", [])
        if (not isinstance(low_text_pages, list)
                or any(type(page) is not int or page not in seen_pages for page in low_text_pages)):
            return None, "invalid_cache"
        return source, None
    except (ValueError, TypeError):
        return None, "invalid_cache"
