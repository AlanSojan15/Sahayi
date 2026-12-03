"""Small text helpers shared by the chunker, the embedder and the retriever."""
from __future__ import annotations

import re

WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")

STOPWORDS = frozenset("""a an and are as at be by can could do does for from have how i if in is it its me my of on or our so than that the their
them then there these they this to us was we what when where which who why will with would you your please tell about get got
long take takes much many should need want""".split())


def words(text: str) -> list[str]:
    return WORD.findall(text.lower())


def stem(word: str) -> str:
    """A deliberately crude stemmer, only used to check whether query words appear in a chunk."""
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def content_terms(text: str) -> list[str]:
    return [w for w in words(text) if w not in STOPWORDS and len(w) > 1]
