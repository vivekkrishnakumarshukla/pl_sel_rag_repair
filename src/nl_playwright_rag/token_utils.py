from __future__ import annotations

import re
from typing import Iterable


def estimate_token_count(text: str) -> int:
    """Conservative token estimate without adding tokenizer dependencies.

    OpenAI embedding models reject very large individual inputs. Code/YAML tends to
    tokenize denser than plain English, so this estimate intentionally overcounts.
    """
    if not text:
        return 0
    # Count words plus punctuation/operator groups, then blend with char density.
    lexical = len(re.findall(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]", text))
    char_based = max(1, len(text) // 3)
    return max(lexical, char_based)


def truncate_to_token_budget(text: str, max_tokens: int) -> str:
    if estimate_token_count(text) <= max_tokens:
        return text
    # Use a conservative char cap. This is a final guard; vector_store should
    # already split content into smaller chunks before embedding.
    max_chars = max(500, int(max_tokens * 2.2))
    truncated = text[:max_chars]
    while estimate_token_count(truncated) > max_tokens and len(truncated) > 500:
        truncated = truncated[: int(len(truncated) * 0.85)]
    return truncated + "\n/* ...embedding input truncated to stay within provider token limit... */"


def split_text_safely(text: str, max_tokens: int, overlap_tokens: int = 200) -> list[str]:
    """Split large source text into embedding-safe chunks.

    This keeps chunks readable by preferring natural boundaries: class/method
    separators, lines, and paragraphs. Overlap is approximate and character-based
    because we intentionally avoid tokenizer-specific dependencies.
    """
    text = text or ""
    if estimate_token_count(text) <= max_tokens:
        return [text]

    max_chars = max(1200, int(max_tokens * 2.2))
    overlap_chars = max(0, int(overlap_tokens * 2.2))
    lines = text.splitlines(keepends=True)
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for line in lines:
        # If one physical line is huge, hard-split it.
        if len(line) > max_chars:
            if current:
                chunks.append("".join(current))
                current = []
                current_len = 0
            start = 0
            while start < len(line):
                end = min(len(line), start + max_chars)
                chunks.append(line[start:end])
                start = max(end - overlap_chars, end)
            continue

        if current and current_len + len(line) > max_chars:
            chunk = "".join(current)
            chunks.append(chunk)
            overlap = chunk[-overlap_chars:] if overlap_chars else ""
            current = [overlap, line] if overlap else [line]
            current_len = len(overlap) + len(line)
        else:
            current.append(line)
            current_len += len(line)

    if current:
        chunks.append("".join(current))

    # Final guard in case dense code/YAML still estimates too high.
    guarded: list[str] = []
    for chunk in chunks:
        if estimate_token_count(chunk) <= max_tokens:
            guarded.append(chunk)
        else:
            guarded.extend(_hard_split_by_estimate(chunk, max_tokens, overlap_chars))
    return [c for c in guarded if c.strip()]


def _hard_split_by_estimate(text: str, max_tokens: int, overlap_chars: int) -> list[str]:
    max_chars = max(800, int(max_tokens * 1.6))
    parts: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + max_chars)
        part = text[start:end]
        while estimate_token_count(part) > max_tokens and len(part) > 500:
            part = part[: int(len(part) * 0.85)]
            end = start + len(part)
        parts.append(part)
        if end >= len(text):
            break
        start = max(end - overlap_chars, end)
    return parts
