"""Prepare separate file text as one input for analysis."""

import json


def format_source(document, text):
    filename = json.dumps(document["file_name"], ensure_ascii=False)
    return f"File: {filename}\n{text}"


def source_ranges(document, text, budget):
    """Describe UTF-8 byte ranges whose labelled text fits one section."""
    capacity = budget - len(format_source(document, ""))
    if capacity < 1:
        raise ValueError("Source name exceeds the section budget")
    start = byte_start = 0
    while start < len(text):
        end = min(len(text), start + capacity)
        if end < len(text):
            newline = text.rfind("\n", start + capacity // 2, end)
            if newline >= 0:
                end = newline + 1
        size = len(text[start:end].encode("utf-8"))
        yield {"file": document["id"], "offset": byte_start, "length": size}
        byte_start += size
        start = end
