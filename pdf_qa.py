"""Local passage retrieval over cached PDF text; generation stays with Hermes."""

from collections import Counter
import math
import re
import unicodedata


PASSAGE_SIZE = 1800
PASSAGE_OVERLAP = 250
STOP_WORDS = set("a an and are as at be by can did do does for from has have how in is it of on or that the their this to was were what when where which who why with would".split())


def tokens(text):
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)
    return [word for word in re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold())
            if word not in STOP_WORDS and (len(word) > 1 or word.isdigit())]


def pdf_pages(source):
    pages = {}
    for chunk in source["chunks"]:
        for part in chunk:
            pages.setdefault(part["page"], []).append(part["text"])
    return {number: "".join(parts) for number, parts in sorted(pages.items())}


def find_passages(source, query, limit):
    terms = set(tokens(query))
    if not terms:
        raise ValueError("Provide meaningful search keywords, preferably in the PDF's language.")
    passages = []
    for number, text in pdf_pages(source).items():
        for start in range(0, len(text), PASSAGE_SIZE - PASSAGE_OVERLAP):
            excerpt = text[start:start + PASSAGE_SIZE]
            counts = Counter(tokens(excerpt))
            passages.append({"page": number, "start": start, "end": start + len(excerpt),
                             "text": excerpt, "counts": counts, "length": sum(counts.values())})
            if start + PASSAGE_SIZE >= len(text):
                break
    if not passages:
        return []
    average = max(1, sum(p["length"] for p in passages) / len(passages))
    frequency = {term: sum(term in p["counts"] for p in passages) for term in terms}
    ranked = []
    for passage in passages:
        score = 0
        for term in terms:
            count = passage["counts"][term]
            if count:
                weight = math.log(1 + (len(passages) - frequency[term] + 0.5) / (frequency[term] + 0.5))
                score += weight * count * 2.2 / (count + 1.2 * (0.25 + 0.75 * passage["length"] / average))
        if score:
            ranked.append((score, passage))
    ranked.sort(key=lambda item: (-item[0], item[1]["page"], item[1]["start"]))
    results = []
    for score, passage in ranked:
        if any(p["page"] == passage["page"] and
               min(p["end"], passage["end"]) - max(p["start"], passage["start"]) > PASSAGE_OVERLAP
               for p in results):
            continue
        results.append({k: passage[k] for k in ("page", "start", "end", "text")})
        results[-1].update({"citation": f"[p. {passage['page']}]({source['source_url']}#page={passage['page']})",
                           "page_url": f"{source['source_url']}#page={passage['page']}",
                           "matched_terms": sorted(terms & passage["counts"].keys())})
        if len(results) == limit:
            break
    return results
