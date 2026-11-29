from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import stat
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from .models import ArtifactFormat, ArtifactSpec, FormulaCell, TableBlock
from .renderers import MAX_ARCHIVE_BYTES, MAX_ARCHIVE_ENTRIES, MIME_TYPES, RenderedArtifact

MAX_VALIDATION_BYTES = 100 * 1024 * 1024
MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_ZIP_RATIO = 100


class ArtifactValidationError(ValueError):
    """Raised when renderer output fails its format or safety contract."""


def validate_artifact(rendered: RenderedArtifact, spec: ArtifactSpec) -> dict[str, object]:
    path = Path(rendered.path)
    if path.is_symlink() or not path.is_file():
        raise ArtifactValidationError("renderer output is missing or is not a regular file")
    if rendered.format != spec.format.value:
        raise ArtifactValidationError("renderer output format does not match the requested format")
    expected_mime = MIME_TYPES[spec.format]
    if rendered.mime_type != expected_mime:
        raise ArtifactValidationError("renderer output MIME type does not match the requested format")
    size_bytes = path.stat().st_size
    if size_bytes < 1 or size_bytes > MAX_VALIDATION_BYTES:
        raise ArtifactValidationError("renderer output is empty or exceeds the validation size limit")

    payload = path.read_bytes()
    sha256 = hashlib.sha256(payload).hexdigest()
    checks: dict[str, object] = {
        "format": spec.format.value,
        "mime_type": expected_mime,
        "size_bytes": size_bytes,
        "sha256": sha256,
    }
    if spec.format == ArtifactFormat.PDF:
        checks.update(_validate_pdf(path, rendered.metadata, spec))
    elif spec.format in {ArtifactFormat.DOCX, ArtifactFormat.XLSX, ArtifactFormat.PPTX}:
        checks.update(_validate_office(path, spec.format, spec))
    elif spec.format == ArtifactFormat.PNG:
        checks.update(_validate_png(payload))
    elif spec.format == ArtifactFormat.SVG:
        checks.update(_validate_svg(payload))
    elif spec.format == ArtifactFormat.HTML:
        checks.update(_validate_html(payload))
    elif spec.format == ArtifactFormat.JSON:
        try:
            json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ArtifactValidationError("JSON output is not valid UTF-8 JSON") from exc
        checks["syntax"] = "valid-json"
    elif spec.format == ArtifactFormat.YAML:
        import yaml

        try:
            yaml.safe_load(payload.decode("utf-8"))
        except (UnicodeDecodeError, yaml.YAMLError) as exc:
            raise ArtifactValidationError("YAML output is not valid safe YAML") from exc
        checks["syntax"] = "valid-safe-yaml"
    elif spec.format == ArtifactFormat.ZIP:
        checks.update(_validate_zip(path, generated_archive=True))
    elif spec.format == ArtifactFormat.CSV:
        checks.update(_validate_csv(payload))
    else:
        try:
            payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ArtifactValidationError("text output is not valid UTF-8") from exc
        checks["encoding"] = "utf-8"

    checks["valid"] = True
    checks["status"] = "validated"
    return checks


def _validate_pdf(path: Path, metadata: dict[str, object], spec: ArtifactSpec) -> dict[str, object]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(path, strict=True)
        if reader.is_encrypted:
            raise ArtifactValidationError("encrypted PDF output is not supported")
        page_count = len(reader.pages)
        if page_count < 1 or page_count > 1000:
            raise ArtifactValidationError("PDF page count is outside the supported range")
        expected_pages = spec.copies if spec.kind == "shipping_label" else None
        if expected_pages is not None and page_count != expected_pages:
            raise ArtifactValidationError("PDF label count does not match the requested copy count")

        from .pdf import _page_points

        expected_width, expected_height = _page_points(spec)
        page_sizes: list[list[float]] = []
        page_text: list[str] = []
        has_embedded_font = False
        for page in reader.pages:
            width = float(page.mediabox.width)
            height = float(page.mediabox.height)
            if not math.isclose(width, expected_width, abs_tol=0.2) or not math.isclose(height, expected_height, abs_tol=0.2):
                raise ArtifactValidationError("PDF page geometry does not match the requested dimensions")
            page_sizes.append([round(width, 4), round(height, 4)])
            page_text.append(page.extract_text() or "")
            fonts = page.get("/Resources", {}).get("/Font", {})
            if hasattr(fonts, "get_object"):
                fonts = fonts.get_object()
            for font_ref in fonts.values():
                font = font_ref.get_object() if hasattr(font_ref, "get_object") else font_ref
                descriptor_ref = font.get("/FontDescriptor")
                if descriptor_ref is not None:
                    descriptor = descriptor_ref.get_object() if hasattr(descriptor_ref, "get_object") else descriptor_ref
                    if any(key in descriptor for key in ("/FontFile", "/FontFile2", "/FontFile3")):
                        has_embedded_font = True
        if not has_embedded_font:
            raise ArtifactValidationError("PDF output must embed a usable font")
        text = "\n".join(page_text)
        result: dict[str, object] = {
            "page_count": page_count,
            "page_size_points": page_sizes[0],
            "page_size_mm": [round(page_sizes[0][0] * 25.4 / 72, 4), round(page_sizes[0][1] * 25.4 / 72, 4)],
            "embedded_font": True,
        }
        if spec.kind == "shipping_label":
            if "SAMPLE / DUMMY — NOT VALID FOR SHIPPING" not in text:
                raise ArtifactValidationError("dummy shipping label is missing its non-operational marking")
            references = metadata.get("dummy_tracking_ids")
            if not isinstance(references, list) or len(references) != page_count:
                raise ArtifactValidationError("dummy shipping label metadata is missing tracking references")
            for page_index, reference in enumerate(references):
                if not isinstance(reference, str) or not re.fullmatch(r"DUMMY-[A-F0-9]{8}", reference):
                    raise ArtifactValidationError("dummy shipping label reference is malformed")
                if reference not in page_text[page_index]:
                    raise ArtifactValidationError("printed dummy reference does not match its barcode payload")
            if metadata.get("barcode_payload") != references[0]:
                raise ArtifactValidationError("barcode value does not match the printed dummy reference")
            result["dummy_tracking_ids"] = references
        return result
    except ArtifactValidationError:
        raise
    except Exception as exc:
        raise ArtifactValidationError("PDF output could not be opened or parsed") from exc


def _validate_zip(path: Path, *, generated_archive: bool) -> dict[str, object]:
    entry_limit = MAX_ARCHIVE_ENTRIES if generated_archive else 2000
    total_limit = MAX_ARCHIVE_BYTES if generated_archive else MAX_ZIP_UNCOMPRESSED_BYTES
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if generated_archive and not entries:
                raise ArtifactValidationError("ZIP output must contain at least one file")
            if len(entries) > entry_limit:
                raise ArtifactValidationError("ZIP output has too many entries")
            total_size = 0
            names: set[str] = set()
            for entry in entries:
                name = entry.filename
                if name in names:
                    raise ArtifactValidationError("ZIP output contains duplicate entry names")
                names.add(name)
                if "\\" in name or name.startswith(("/", "\\")):
                    raise ArtifactValidationError("ZIP output contains an unsafe path")
                parts = [part for part in name.rstrip("/").split("/") if part]
                if any(part in {".", ".."} for part in parts):
                    raise ArtifactValidationError("ZIP output contains a path traversal entry")
                if not entry.is_dir():
                    mode = entry.external_attr >> 16
                    if stat.S_ISLNK(mode):
                        raise ArtifactValidationError("ZIP output cannot contain symbolic links")
                if entry.flag_bits & 0x1:
                    raise ArtifactValidationError("encrypted ZIP entries are not supported")
                total_size += entry.file_size
                if total_size > total_limit:
                    raise ArtifactValidationError("ZIP output exceeds the uncompressed size limit")
                if entry.file_size > 0 and (entry.compress_size == 0 or entry.file_size / entry.compress_size > MAX_ZIP_RATIO):
                    raise ArtifactValidationError("ZIP output has an unsafe compression ratio")
            bad_entry = archive.testzip()
            if bad_entry is not None:
                raise ArtifactValidationError("ZIP output failed CRC validation")
            return {"archive_entries": len(entries), "uncompressed_bytes": total_size}
    except ArtifactValidationError:
        raise
    except (OSError, zipfile.BadZipFile, EOFError) as exc:
        raise ArtifactValidationError("ZIP output could not be opened or validated") from exc


def _validate_office(
    path: Path, file_format: ArtifactFormat, spec: ArtifactSpec | None = None
) -> dict[str, object]:
    required_parts = {
        ArtifactFormat.DOCX: "word/document.xml",
        ArtifactFormat.XLSX: "xl/workbook.xml",
        ArtifactFormat.PPTX: "ppt/presentation.xml",
    }
    zip_info = _validate_zip(path, generated_archive=False)
    try:
        with zipfile.ZipFile(path) as archive:
            if required_parts[file_format] not in archive.namelist():
                raise ArtifactValidationError("Office package is missing its main document part")
        formulas: list[tuple[str, str, str]] = []
        if file_format == ArtifactFormat.DOCX:
            from docx import Document

            document = Document(path)
            content_count = len(document.paragraphs) + len(document.tables)
        elif file_format == ArtifactFormat.XLSX:
            from openpyxl import load_workbook

            workbook = load_workbook(path, read_only=True, data_only=False, keep_links=False)
            content_count = len(workbook.sheetnames)
            formulas = [
                (sheet.title, cell.coordinate, cell.value)
                for sheet in workbook.worksheets
                for row in sheet.iter_rows()
                for cell in row
                if cell.data_type == "f"
            ]
            workbook.close()
            if formulas:
                if spec is not None and not spec.template_artifact_id:
                    expected_formulas = [
                        value.formula
                        for block in spec.content
                        if isinstance(block, TableBlock)
                        for row in block.rows
                        for value in row
                        if isinstance(value, FormulaCell)
                    ]
                    actual_formulas = [formula for _sheet, _cell, formula in formulas]
                    if actual_formulas != expected_formulas:
                        raise ArtifactValidationError("XLSX formulas do not match the validated artifact specification")
                    with zipfile.ZipFile(path) as archive:
                        workbook_xml = ElementTree.fromstring(archive.read("xl/workbook.xml"))
                    calc_pr = next(
                        (element for element in workbook_xml if element.tag.split("}")[-1] == "calcPr"),
                        None,
                    )
                    if calc_pr is None or calc_pr.attrib.get("fullCalcOnLoad") != "1":
                        raise ArtifactValidationError("XLSX formulas must be recalculated by the spreadsheet engine on open")
                    cached_workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
                    try:
                        if any(cached_workbook[sheet][cell].value != "#N/A" for sheet, cell, _formula in formulas):
                            raise ArtifactValidationError("XLSX formula cache must remain explicitly unverified")
                    finally:
                        cached_workbook.close()
        else:
            from pptx import Presentation

            presentation = Presentation(path)
            content_count = len(presentation.slides)
        result: dict[str, object] = {"office_package": "valid", "content_units": content_count, **zip_info}
        if file_format == ArtifactFormat.XLSX and formulas:
            result["formula_count"] = len(formulas)
            if spec is not None and not spec.template_artifact_id:
                result["formula_calculation"] = "recalculate_on_open; cached_result_unverified"
        return result
    except ArtifactValidationError:
        raise
    except Exception as exc:
        raise ArtifactValidationError("Office output could not be opened by its format parser") from exc


def _validate_png(payload: bytes) -> dict[str, object]:
    from PIL import Image

    try:
        with Image.open(io.BytesIO(payload)) as image:
            if image.format != "PNG":
                raise ArtifactValidationError("PNG output has the wrong image signature")
            width, height = image.size
            if width < 1 or height < 1 or width * height > 40_000_000:
                raise ArtifactValidationError("PNG dimensions are outside the supported range")
            image.verify()
        return {"image_width": width, "image_height": height, "image_format": "PNG"}
    except ArtifactValidationError:
        raise
    except Exception as exc:
        raise ArtifactValidationError("PNG output could not be decoded") from exc


class _HTMLSafetyParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.error: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "iframe", "object", "embed", "base"}:
            self.error = "active or remote HTML elements are not allowed"
            return
        for name, value in attrs:
            lowered_name = name.lower()
            lowered_value = (value or "").strip().lower()
            if lowered_name.startswith("on"):
                self.error = "HTML event handlers are not allowed"
                return
            if lowered_name in {"src", "srcset", "action", "formaction", "xlink:href"}:
                self.error = "HTML resource URLs are not allowed"
                return
            if lowered_name == "href" and lowered_value and not lowered_value.startswith("#"):
                self.error = "external HTML URLs are not allowed"
                return
            if lowered_name == "style" and ("url(" in lowered_value or "@import" in lowered_value):
                self.error = "HTML CSS resource URLs are not allowed"
                return


def _validate_html(payload: bytes) -> dict[str, object]:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ArtifactValidationError("HTML output is not valid UTF-8") from exc
    parser = _HTMLSafetyParser()
    try:
        parser.feed(text)
        parser.close()
    except Exception as exc:
        raise ArtifactValidationError("HTML output is malformed") from exc
    if parser.error:
        raise ArtifactValidationError(parser.error)
    if re.search(r"url\s*\(|@import", text, re.IGNORECASE):
        raise ArtifactValidationError("HTML CSS resource URLs are not allowed")
    return {"markup": "valid-html", "external_resources": 0}


def _validate_svg(payload: bytes) -> dict[str, object]:
    try:
        root = ElementTree.fromstring(payload)
    except (ElementTree.ParseError, UnicodeDecodeError) as exc:
        raise ArtifactValidationError("SVG output is malformed XML") from exc
    if root.tag.split("}")[-1].lower() != "svg":
        raise ArtifactValidationError("SVG document root must be svg")
    for element in root.iter():
        tag = element.tag.split("}")[-1].lower()
        if tag in {"script", "foreignobject", "iframe", "object", "embed"}:
            raise ArtifactValidationError("active SVG elements are not allowed")
        for name, value in element.attrib.items():
            local_name = name.split("}")[-1].lower()
            lowered_value = value.strip().lower()
            if local_name.startswith("on"):
                raise ArtifactValidationError("SVG event handlers are not allowed")
            if local_name in {"href", "src"} and lowered_value and not lowered_value.startswith("#"):
                raise ArtifactValidationError("external SVG resource URLs are not allowed")
            if local_name == "style" and ("url(" in lowered_value or "@import" in lowered_value):
                raise ArtifactValidationError("SVG CSS resource URLs are not allowed")
        if tag == "style" and element.text and re.search(r"url\s*\(|@import", element.text, re.IGNORECASE):
            raise ArtifactValidationError("SVG CSS resource URLs are not allowed")
    return {"markup": "valid-svg", "external_resources": 0}


def _validate_csv(payload: bytes) -> dict[str, object]:
    try:
        text = payload.decode("utf-8")
        rows = list(csv.reader(io.StringIO(text), strict=True))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ArtifactValidationError("CSV output is malformed or not UTF-8") from exc
    if len(rows) > 100_000 or sum(len(row) for row in rows) > 100_000:
        raise ArtifactValidationError("CSV output exceeds the row or cell limit")
    for row in rows:
        for cell in row:
            stripped = cell.lstrip(" \t\r\n")
            if re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", stripped):
                continue
            if stripped[:1] in {"=", "+", "-", "@"} or cell.startswith(("\t", "\r", "\n")):
                raise ArtifactValidationError("CSV contains an unescaped spreadsheet formula prefix")
    return {"rows": len(rows), "cells": sum(len(row) for row in rows), "encoding": "utf-8"}
