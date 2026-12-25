"""Print and email helpers for Desk graphic research notes."""
from __future__ import annotations

import html
import re

_SCRIPT_RE = re.compile(r"<script\b[^>]*>[\s\S]*?</script>", re.I)
_PRINT_CSS = (
    "<style>"
    "@media print{"
    "html,body{-webkit-print-color-adjust:exact;print-color-adjust:exact;}"
    "}"
    "</style>"
)
_PRINT_SCRIPT = (
    "<script>"
    "window.addEventListener('load',function(){"
    "setTimeout(function(){window.print()},250)"
    "});"
    "</script>"
)


def strip_note_scripts(raw: str) -> str:
    return _SCRIPT_RE.sub("", raw or "")


def note_filename(title: str, ext: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", (title or "").strip()).strip("_") or "Research_Note"
    slug = slug[:80]
    ext = ext if ext.startswith(".") else f".{ext}"
    return f"DGA_Capital_{slug}{ext}"


def graphic_print_html(raw_html: str, title: str = "", *, autoprint: bool = False) -> str:
    """A printable copy of the stored graphic note. Scripts in the note are removed."""
    doc = strip_note_scripts(raw_html).strip()
    if not doc:
        raise ValueError("This note has no graphic page to print.")
    extra = _PRINT_CSS + (_PRINT_SCRIPT if autoprint else "")
    lower = doc.lower()
    if "</head>" in lower:
        idx = lower.rfind("</head>")
        doc = doc[:idx] + extra + doc[idx:]
    elif "<body" in lower:
        doc = extra + doc
    else:
        safe_title = html.escape(title or "Research note")
        doc = (
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            f"<title>{safe_title}</title>{extra}</head><body>{doc}</body></html>"
        )
    return doc
