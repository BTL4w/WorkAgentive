"""Rank original page slices locally and retain their citation offsets."""

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from math import log1p

_WORD = re.compile(r"\w+")
_LINE = re.compile(r"[^\r\n]+")


@dataclass(frozen=True, slots=True)
class PagePassage:
    start: int
    end: int
    text: str
    rank: int = 1


def _words(text: str) -> list[str]:
    return _WORD.findall(unicodedata.normalize("NFKC", text).casefold())


def _slice(text: str, start: int, end: int) -> PagePassage:
    original = text[start:end]
    trimmed = original.strip()
    start += len(original) - len(original.lstrip())
    return PagePassage(start, start + len(trimmed), trimmed)


def _fit_end(text: str, start: int, end: int, max_text_bytes: int | None) -> int:
    if max_text_bytes is None or _json_text_size(text[start:end]) <= max_text_bytes:
        return end
    low = start
    while low + 1 < end:
        middle = (low + end) // 2
        if _json_text_size(text[start:middle]) <= max_text_bytes:
            low = middle
        else:
            end = middle
    return low


def _json_text_size(value: str) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode())


def _windows(
    text: str, start: int, max_chars: int, max_text_bytes: int | None
) -> Iterator[PagePassage]:
    overlap = min(100, max_chars // 4)
    while start < len(text):
        end = _fit_end(text, start, min(start + max_chars, len(text)), max_text_bytes)
        if end < len(text):
            search_start = end - min(overlap, (end - start) // 4)
            newline = text.rfind("\n", search_start, end)
            sentence_end = max(
                text.rfind(separator, search_start, end) for separator in (". ", "! ", "? ")
            )
            space = text.rfind(" ", search_start, end)
            if newline >= 0:
                end = newline + 1
            elif sentence_end >= 0:
                end = sentence_end + 2
            elif space >= 0:
                end = space + 1
        passage = _slice(text, start, end)
        if passage.text:
            yield passage
        if end == len(text):
            break
        start = end - min(overlap, (end - start) // 4)


def _rank(passages: tuple[PagePassage, ...], query: str) -> list[PagePassage]:
    query_terms = sorted(set(_words(query)))
    documents = [Counter(_words(passage.text)) for passage in passages]
    frequencies = {term: sum(term in document for document in documents) for term in query_terms}
    size = len(documents)
    idf = {
        term: log1p((size - count + 0.5) / (count + 0.5))
        for term, count in frequencies.items()
        if count
    }
    if not idf:
        return []

    lengths = [document.total() for document in documents]
    average_length = sum(lengths) / size
    scored: list[tuple[float, PagePassage]] = []
    for passage, document, length in zip(passages, documents, lengths, strict=True):
        # BM25 term saturation (k1=1.2) and document length normalization (b=0.75).
        length_norm = 1.2 * (0.25 + 0.75 * length / average_length)
        score = sum(
            weight * document[term] * 2.2 / (document[term] + length_norm)
            for term, weight in idf.items()
        )
        if score > 0:
            scored.append((score, passage))
    return [passage for _, passage in sorted(scored, key=lambda row: (-row[0], row[1].start))]


def select_page_passages(
    text: str,
    query: str,
    *,
    max_passages: int = 3,
    max_chars: int = 800,
    max_text_bytes: int | None = None,
) -> tuple[PagePassage, ...]:
    """Return nonoverlapping, exact excerpts in source order."""
    if max_passages <= 0 or max_chars <= 0 or (max_text_bytes is not None and max_text_bytes < 8):
        return ()
    windows = tuple(_windows(text, 0, max_chars, max_text_bytes))
    ranked = _rank(windows, query)
    if not ranked:
        # Skip short navigation lines when a more substantial line is available.
        for line in _LINE.finditer(text):
            trimmed = line[0].strip()
            if len(trimmed) >= min(80, max_chars):
                start = line.start() + len(line[0]) - len(line[0].lstrip())
                return (next(_windows(text, start, max_chars, max_text_bytes)),)
        return windows[:1]

    selected: list[PagePassage] = []
    for passage in ranked:
        if any(passage.start < other.end and other.start < passage.end for other in selected):
            continue
        selected.append(replace(passage, rank=len(selected) + 1))
        if len(selected) == max_passages:
            break
    return tuple(sorted(selected, key=lambda passage: passage.start))
