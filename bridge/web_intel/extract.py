"""Structured HTML DOM and PyMuPDF PDF extraction for untrusted web sources."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any

from web_intel.security import sanitize_untrusted_content, score_source_authority

EXTRACTOR_VERSION = "aoi-extract-v2"

# ── 2. Structured HTML & PDF Content Extractor ───────────────────────────────


class _StructuredHTMLParser(HTMLParser):
    """Lightweight stdlib DOM extractor stripping nav/footer/script/ads boilerplate."""

    _SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe", "nav", "footer", "aside", "form"}
    _BLOCK_TAGS = {"p", "div", "section", "article", "main", "li", "tr", "br", "blockquote", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.in_title = False
        self.in_heading: str | None = None
        self.in_pre = False
        self.title = ""
        self.meta: dict[str, str] = {}
        self.headings: list[str] = []
        self.code_blocks: list[str] = []
        self.links: list[dict[str, str]] = []
        self._cur_heading: list[str] = []
        self._cur_code: list[str] = []
        self._cur_link_href: str | None = None
        self._cur_link_text: list[str] = []
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "meta":
            key = (attr_map.get("name") or attr_map.get("property") or "").lower()
            val = attr_map.get("content", "").strip()
            if key and val and key not in self.meta:
                self.meta[key] = val[:300]
        elif t == "link" and attr_map.get("rel", "").lower() == "canonical":
            if attr_map.get("href"):
                self.meta["canonical"] = attr_map["href"].strip()[:500]
        if t in self._SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return
        if t == "title":
            self.in_title = True
        elif t in {"h1", "h2", "h3"}:
            self.in_heading = t
            self._cur_heading = []
            self._chunks.append("\n")
        elif t == "pre":
            self.in_pre = True
            self._cur_code = []
            self._chunks.append("\n")
        elif t == "a":
            href = attr_map.get("href", "").strip()
            if href.startswith(("http://", "https://")):
                self._cur_link_href = href
                self._cur_link_text = []
        elif t in self._BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self.skip_depth > 0:
            self.skip_depth -= 1
            return
        if self.skip_depth > 0:
            return
        if t == "title":
            self.in_title = False
        elif t == self.in_heading:
            h_txt = re.sub(r"\s+", " ", "".join(self._cur_heading)).strip()
            if h_txt and len(self.headings) < 25:
                self.headings.append(h_txt[:160])
            self.in_heading = None
            self._chunks.append("\n")
        elif t == "pre" and self.in_pre:
            code_txt = "".join(self._cur_code).strip()
            if code_txt and len(self.code_blocks) < 10:
                self.code_blocks.append(code_txt[:1200])
            self.in_pre = False
            self._chunks.append("\n")
        elif t == "a" and self._cur_link_href:
            l_txt = re.sub(r"\s+", " ", "".join(self._cur_link_text)).strip()
            if l_txt and len(self.links) < 30:
                self.links.append({"text": l_txt[:100], "url": self._cur_link_href})
            self._cur_link_href = None
            self._cur_link_text = []
        elif t in self._BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        if self.in_title:
            self.title += data
            return
        if self.in_heading:
            self._cur_heading.append(data)
        if self.in_pre:
            self._cur_code.append(data)
        if self._cur_link_href is not None:
            self._cur_link_text.append(data)
        self._chunks.append(data)


def extract_structured_html(raw_html: str, url: str, max_chars: int = 9000) -> dict[str, Any]:
    parser = _StructuredHTMLParser()
    try:
        parser.feed(raw_html)
    except Exception:
        pass
    title = re.sub(r"\s+", " ", parser.title or parser.meta.get("og:title") or "").strip()
    raw_lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in "".join(parser._chunks).splitlines()]
    non_empty = [ln for ln in raw_lines if len(ln) > 1]
    body_text = "\n".join(non_empty)
    safe_text, inj_count = sanitize_untrusted_content(body_text[:max_chars])

    # Detect JS-rendered SPA shell needing browser escalation
    is_js_shell = (
        len(safe_text) < 220
        and len(raw_html) > 1200
        and bool(
            re.search(
                r'(?:id="(?:root|app|__next|__nuxt)"|window\.__INITIAL_STATE__|enable JavaScript|noscript)',
                raw_html,
                re.I,
            )
        )
    )
    auth_score, auth_tier = score_source_authority(url)
    return {
        "title": title[:200] or url,
        "author": parser.meta.get("author") or parser.meta.get("article:author") or "",
        "published_at": (
            parser.meta.get("article:published_time")
            or parser.meta.get("pubdate")
            or parser.meta.get("date")
            or ""
        ),
        "updated_at": parser.meta.get("article:modified_time") or "",
        "description": parser.meta.get("description") or parser.meta.get("og:description") or "",
        "canonical_url": parser.meta.get("canonical") or url,
        "headings": parser.headings,
        "code_blocks": parser.code_blocks,
        "links": parser.links,
        "text": safe_text,
        "char_count": len(safe_text),
        "is_js_shell": is_js_shell,
        "injection_signals_detected": inj_count,
        "authority_score": auth_score,
        "authority_tier": auth_tier,
        "trust_level": "untrusted_external_web",
        "extractor_version": EXTRACTOR_VERSION,
    }


def extract_pdf_bytes(raw_bytes: bytes, url: str, max_chars: int = 9000) -> dict[str, Any]:
    text = ""
    title = url.rsplit("/", 1)[-1] or "Document.pdf"
    pages = 0
    try:
        import fitz  # PyMuPDF

        doc = fitz.open(stream=raw_bytes, filetype="pdf")
        pages = len(doc)
        if doc.metadata and doc.metadata.get("title"):
            title = str(doc.metadata["title"]).strip()[:200]
        parts: list[str] = []
        for i in range(min(pages, 15)):
            parts.append(doc[i].get_text("text"))
        text = "\n".join(parts).strip()
        doc.close()
    except Exception as exc:
        text = f"[PDF extraction error: {exc}]"
    safe_text, inj_count = sanitize_untrusted_content(text[:max_chars])
    auth_score, auth_tier = score_source_authority(url)
    return {
        "title": title,
        "author": "",
        "published_at": "",
        "updated_at": "",
        "description": f"PDF document ({pages} pages)",
        "canonical_url": url,
        "headings": [],
        "code_blocks": [],
        "links": [],
        "text": safe_text,
        "char_count": len(safe_text),
        "is_js_shell": False,
        "injection_signals_detected": inj_count,
        "authority_score": auth_score,
        "authority_tier": auth_tier,
        "trust_level": "untrusted_external_web",
        "extractor_version": f"{EXTRACTOR_VERSION}-pdf",
    }


