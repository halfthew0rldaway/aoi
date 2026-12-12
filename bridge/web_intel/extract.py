"""Structured HTML DOM, tables, JSON-LD, Markdown, and PyMuPDF PDF extraction for untrusted web sources."""

from __future__ import annotations

import hashlib
import json
import os
import re
from html.parser import HTMLParser
from typing import Any

from web_intel.security import sanitize_untrusted_content, score_source_authority

EXTRACTOR_VERSION = "aoi-extract-v3"
_MAX_TABLES = 12
_MAX_TABLE_ROWS = 60
_MAX_TABLE_COLS = 16
_MAX_JSON_LD_ITEMS = 8
_MAX_JSON_LD_BYTES = 64 * 1024
_MAX_FORMS = 10


def _clean_ws(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _table_to_markdown(table: dict[str, Any]) -> str:
    headers: list[str] = list(table.get("headers") or [])
    rows: list[list[str]] = list(table.get("rows") or [])
    if not headers and not rows:
        return ""
    col_count = max(len(headers), max((len(r) for r in rows), default=0))
    if col_count == 0:
        return ""
    norm_headers = [
        (headers[i] if i < len(headers) else f"Col {i + 1}").replace("|", "\\|")
        for i in range(col_count)
    ]
    lines = [
        "| " + " | ".join(norm_headers) + " |",
        "| " + " | ".join("---" for _ in range(col_count)) + " |",
    ]
    for row in rows[:30]:
        padded = [(row[i] if i < len(row) else "").replace("|", "\\|") for i in range(col_count)]
        lines.append("| " + " | ".join(padded) + " |")
    return "\n".join(lines)


def _extract_schema_highlights(json_ld_items: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract clean, non-fabricated highlights from parsed JSON-LD objects."""
    products: list[dict[str, Any]] = []
    article: dict[str, Any] = {}
    schemas: list[str] = []

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node[:20]:
                _walk(item)
            return
        if not isinstance(node, dict):
            return
        if "@graph" in node and isinstance(node["@graph"], list):
            _walk(node["@graph"])

        raw_type = node.get("@type")
        types = [str(t) for t in raw_type] if isinstance(raw_type, list) else ([str(raw_type)] if raw_type else [])
        for t in types:
            if t and t not in schemas:
                schemas.append(t)

        lowered = {t.lower() for t in types}
        if lowered & {"article", "newsarticle", "blogposting", "techarticle", "scholarlyarticle"}:
            if not article:
                author_val = node.get("author")
                if isinstance(author_val, dict):
                    author_str = str(author_val.get("name") or "")
                elif isinstance(author_val, list):
                    author_str = ", ".join(
                        str(a.get("name") if isinstance(a, dict) else a)
                        for a in author_val[:4]
                    )
                else:
                    author_str = str(author_val or "")
                article = {
                    "headline": str(node.get("headline") or node.get("name") or "")[:240],
                    "author": author_str[:160],
                    "date_published": str(node.get("datePublished") or "")[:64],
                    "date_modified": str(node.get("dateModified") or "")[:64],
                }

        if "product" in lowered and len(products) < 12:
            offers = node.get("offers")
            offer = offers[0] if isinstance(offers, list) and offers else (offers if isinstance(offers, dict) else {})
            agg = node.get("aggregateRating") if isinstance(node.get("aggregateRating"), dict) else {}
            brand = node.get("brand")
            brand_name = brand.get("name") if isinstance(brand, dict) else brand
            prod = {
                "name": str(node.get("name") or "")[:200],
                "brand": str(brand_name or "")[:100],
                "sku": str(node.get("sku") or "")[:80],
                "price": str(offer.get("price") or offer.get("lowPrice") or "")[:40],
                "currency": str(offer.get("priceCurrency") or "")[:12],
                "availability": str(offer.get("availability") or "").rsplit("/", 1)[-1][:60],
                "rating": str(agg.get("ratingValue") or "")[:16],
                "review_count": str(agg.get("reviewCount") or "")[:16],
            }
            if prod["name"] or prod["price"]:
                products.append(prod)

    for item in json_ld_items:
        _walk(item)

    return {
        "schema_types": schemas[:15],
        "article": {k: v for k, v in article.items() if v} if article else {},
        "products": products,
    }


class _StructuredHTMLParser(HTMLParser):
    """Lightweight stdlib DOM extractor preserving structure, tables, lists, JSON-LD, and forms."""

    _SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe", "nav", "footer", "aside"}
    _BLOCK_TAGS = {"p", "div", "section", "article", "main", "tr", "br", "blockquote", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.in_json_ld = False
        self._cur_json_ld: list[str] = []
        self.json_ld_raw: list[str] = []

        self.in_title = False
        self.in_heading: str | None = None
        self.in_pre = False
        self.in_li = False
        self.list_stack: list[str] = []

        self.title = ""
        self.meta: dict[str, str] = {}
        self.og: dict[str, str] = {}
        self.headings: list[str] = []
        self.code_blocks: list[str] = []
        self.links: list[dict[str, str]] = []
        self.tables: list[dict[str, Any]] = []
        self.forms: list[dict[str, Any]] = []

        self._cur_heading: list[str] = []
        self._cur_code: list[str] = []
        self._cur_link_href: str | None = None
        self._cur_link_text: list[str] = []
        self._chunks: list[str] = []
        self._md_chunks: list[str] = []

        # Table parsing state
        self._in_table = False
        self._in_thead = False
        self._in_row = False
        self._cell_tag: str | None = None
        self._cur_cell: list[str] = []
        self._cur_row: list[str] = []
        self._cur_table_headers: list[str] = []
        self._cur_table_rows: list[list[str]] = []

        # Form metadata state (read-only structure, never submits)
        self._cur_form: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if t == "script":
            stype = attr_map.get("type", "").strip().lower()
            if stype == "application/ld+json" and len(self.json_ld_raw) < _MAX_JSON_LD_ITEMS:
                self.in_json_ld = True
                self._cur_json_ld = []
                return
            self.skip_depth += 1
            return

        if t == "meta":
            key = (attr_map.get("name") or attr_map.get("property") or "").lower()
            val = attr_map.get("content", "").strip()
            if key and val:
                if key not in self.meta:
                    self.meta[key] = val[:300]
                if key.startswith(("og:", "twitter:", "article:")) and key not in self.og:
                    self.og[key] = val[:300]
        elif t == "link" and attr_map.get("rel", "").lower() == "canonical":
            if attr_map.get("href"):
                self.meta["canonical"] = attr_map["href"].strip()[:500]

        if t in self._SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return

        if t == "form":
            if len(self.forms) < _MAX_FORMS:
                self._cur_form = {
                    "action": attr_map.get("action", "")[:240],
                    "method": (attr_map.get("method") or "get").upper()[:12],
                    "fields": [],
                }
            return
        if self._cur_form is not None and t in {"input", "select", "textarea"}:
            ftype = attr_map.get("type", t).lower()
            if ftype != "password" and len(self._cur_form["fields"]) < 20:
                self._cur_form["fields"].append(
                    {
                        "tag": t,
                        "type": ftype[:24],
                        "name": attr_map.get("name", "")[:64],
                        "placeholder": attr_map.get("placeholder", "")[:80],
                    }
                )
            return

        if t == "table" and not self._in_table and len(self.tables) < _MAX_TABLES:
            self._in_table = True
            self._in_thead = False
            self._in_row = False
            self._cur_table_headers = []
            self._cur_table_rows = []
            self._chunks.append("\n")
            return
        if self._in_table:
            if t == "thead":
                self._in_thead = True
            elif t == "tr" and len(self._cur_table_rows) < _MAX_TABLE_ROWS:
                self._in_row = True
                self._cur_row = []
            elif t in {"th", "td"} and self._in_row and len(self._cur_row) < _MAX_TABLE_COLS:
                self._cell_tag = t
                self._cur_cell = []
            return

        if t == "title":
            self.in_title = True
        elif t in {"h1", "h2", "h3", "h4"}:
            self.in_heading = t
            self._cur_heading = []
            self._chunks.append("\n")
            self._md_chunks.append("\n")
        elif t == "pre":
            self.in_pre = True
            self._cur_code = []
            self._chunks.append("\n")
            self._md_chunks.append("\n```\n")
        elif t in {"ul", "ol"}:
            self.list_stack.append(t)
            self._chunks.append("\n")
            self._md_chunks.append("\n")
        elif t == "li":
            self.in_li = True
            prefix = "1. " if (self.list_stack and self.list_stack[-1] == "ol") else "- "
            self._chunks.append("\n" + prefix)
            self._md_chunks.append("\n" + prefix)
        elif t == "a":
            href = attr_map.get("href", "").strip()
            if href.startswith(("http://", "https://")):
                self._cur_link_href = href
                self._cur_link_text = []
        elif t in self._BLOCK_TAGS:
            self._chunks.append("\n")
            self._md_chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "script" and self.in_json_ld:
            raw_ld = "".join(self._cur_json_ld).strip()
            if raw_ld and len(raw_ld) <= _MAX_JSON_LD_BYTES:
                self.json_ld_raw.append(raw_ld)
            self.in_json_ld = False
            self._cur_json_ld = []
            return

        if t in self._SKIP_TAGS and self.skip_depth > 0:
            self.skip_depth -= 1
            return
        if self.skip_depth > 0:
            return

        if t == "form" and self._cur_form is not None:
            if self._cur_form["fields"]:
                self.forms.append(self._cur_form)
            self._cur_form = None
            return

        if self._in_table:
            if t in {"th", "td"} and self._cell_tag == t:
                cell_text = _clean_ws("".join(self._cur_cell))[:240]
                self._cur_row.append(cell_text)
                self._cell_tag = None
                self._cur_cell = []
            elif t == "tr" and self._in_row:
                if any(c for c in self._cur_row):
                    if (self._in_thead or not self._cur_table_headers) and not self._cur_table_rows:
                        self._cur_table_headers = list(self._cur_row)
                    else:
                        self._cur_table_rows.append(list(self._cur_row))
                self._in_row = False
                self._cur_row = []
            elif t == "thead":
                self._in_thead = False
            elif t == "table":
                if self._cur_table_headers or self._cur_table_rows:
                    table_obj = {
                        "headers": self._cur_table_headers,
                        "rows": self._cur_table_rows,
                        "row_count": len(self._cur_table_rows),
                    }
                    self.tables.append(table_obj)
                    md_tbl = _table_to_markdown(table_obj)
                    if md_tbl:
                        self._chunks.append("\n" + md_tbl + "\n")
                        self._md_chunks.append("\n" + md_tbl + "\n")
                self._in_table = False
            return

        if t == "title":
            self.in_title = False
        elif t == self.in_heading:
            h_txt = _clean_ws("".join(self._cur_heading))
            if h_txt and len(self.headings) < 35:
                self.headings.append(h_txt[:160])
            level = int(self.in_heading[1]) if self.in_heading and len(self.in_heading) == 2 else 2
            if h_txt:
                self._md_chunks.append(f"{'#' * level} {h_txt}\n")
            self.in_heading = None
            self._chunks.append("\n")
        elif t == "pre" and self.in_pre:
            code_txt = "".join(self._cur_code).strip()
            if code_txt and len(self.code_blocks) < 10:
                self.code_blocks.append(code_txt[:1200])
            self.in_pre = False
            self._chunks.append("\n")
            self._md_chunks.append("\n```\n")
        elif t in {"ul", "ol"} and self.list_stack:
            self.list_stack.pop()
            self._chunks.append("\n")
            self._md_chunks.append("\n")
        elif t == "li":
            self.in_li = False
        elif t == "a" and self._cur_link_href:
            l_txt = _clean_ws("".join(self._cur_link_text))
            if l_txt and len(self.links) < 40:
                self.links.append({"text": l_txt[:100], "url": self._cur_link_href})
            self._cur_link_href = None
            self._cur_link_text = []
        elif t in self._BLOCK_TAGS:
            self._chunks.append("\n")
            self._md_chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self.in_json_ld:
            self._cur_json_ld.append(data)
            return
        if self.skip_depth > 0:
            return
        if self._in_table:
            if self._cell_tag is not None:
                self._cur_cell.append(data)
            return
        if self.in_title:
            self.title += data
            return
        if self.in_heading:
            self._cur_heading.append(data)
            self._chunks.append(data)
            return
        if self.in_pre:
            self._cur_code.append(data)
            self._chunks.append(data)
            self._md_chunks.append(data)
            return
        if self._cur_link_href is not None:
            self._cur_link_text.append(data)
        self._chunks.append(data)
        self._md_chunks.append(data)


def _parse_json_ld(raw_items: list[str]) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for raw in raw_items[:_MAX_JSON_LD_ITEMS]:
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        if isinstance(obj, dict):
            parsed.append(obj)
        elif isinstance(obj, list):
            for entry in obj[:6]:
                if isinstance(entry, dict):
                    parsed.append(entry)
    return parsed


def extract_structured_html(
    raw_html: str,
    url: str,
    max_chars: int = 9000,
    *,
    include_markdown: bool = True,
) -> dict[str, Any]:
    parser = _StructuredHTMLParser()
    try:
        parser.feed(raw_html)
    except Exception:
        pass
    title = _clean_ws(parser.title or parser.meta.get("og:title") or "")
    raw_lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in "".join(parser._chunks).splitlines()]
    non_empty = [ln for ln in raw_lines if len(ln) > 1]
    body_text = "\n".join(non_empty)
    safe_text, inj_count = sanitize_untrusted_content(body_text[:max_chars])

    markdown_out = ""
    if include_markdown:
        md_lines = [re.sub(r"[ \t]+", " ", ln).rstrip() for ln in "".join(parser._md_chunks).splitlines()]
        md_clean: list[str] = []
        blank_run = 0
        for ln in md_lines:
            if not ln.strip():
                blank_run += 1
                if blank_run <= 1:
                    md_clean.append("")
            else:
                blank_run = 0
                md_clean.append(ln)
        raw_md = "\n".join(md_clean).strip()
        if not os.getenv("PYTEST_CURRENT_TEST"):
            try:
                import trafilatura  # type: ignore

                trafi_md = trafilatura.extract(
                    raw_html,
                    url=url,
                    output_format="markdown",
                    include_links=True,
                    include_tables=True,
                    favor_precision=True,
                )
                if isinstance(trafi_md, str) and len(trafi_md.strip()) >= 120:
                    raw_md = trafi_md.strip()
            except Exception:
                pass
        if title and not raw_md.startswith(f"# {title}"):
            raw_md = f"# {title}\n\n{raw_md}" if raw_md else f"# {title}"
        markdown_out, md_inj = sanitize_untrusted_content(raw_md[:max_chars])
        inj_count += md_inj

    json_ld = _parse_json_ld(parser.json_ld_raw)
    schema_highlights = _extract_schema_highlights(json_ld)
    article_meta = schema_highlights.get("article") or {}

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
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "title": title[:200],
                "text": safe_text[:4000],
                "tables": parser.tables[:4],
                "products": schema_highlights.get("products", [])[:4],
            },
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()[:24]

    return {
        "title": title[:200] or url,
        "author": parser.meta.get("author") or parser.meta.get("article:author") or article_meta.get("author") or "",
        "published_at": (
            parser.meta.get("article:published_time")
            or parser.meta.get("pubdate")
            or parser.meta.get("date")
            or article_meta.get("date_published")
            or ""
        ),
        "updated_at": parser.meta.get("article:modified_time") or article_meta.get("date_modified") or "",
        "description": parser.meta.get("description") or parser.meta.get("og:description") or "",
        "canonical_url": parser.meta.get("canonical") or url,
        "headings": parser.headings,
        "code_blocks": parser.code_blocks,
        "links": parser.links,
        "tables": parser.tables,
        "opengraph": parser.og,
        "json_ld": json_ld,
        "schema_types": schema_highlights.get("schema_types", []),
        "products": schema_highlights.get("products", []),
        "forms": parser.forms,
        "markdown": markdown_out,
        "text": safe_text,
        "char_count": len(safe_text),
        "content_fingerprint": fingerprint,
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
    fingerprint = hashlib.sha256(safe_text[:4000].encode("utf-8")).hexdigest()[:24]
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
        "tables": [],
        "opengraph": {},
        "json_ld": [],
        "schema_types": [],
        "products": [],
        "forms": [],
        "markdown": safe_text,
        "text": safe_text,
        "char_count": len(safe_text),
        "content_fingerprint": fingerprint,
        "is_js_shell": False,
        "injection_signals_detected": inj_count,
        "authority_score": auth_score,
        "authority_tier": auth_tier,
        "trust_level": "untrusted_external_web",
        "extractor_version": f"{EXTRACTOR_VERSION}-pdf",
    }
