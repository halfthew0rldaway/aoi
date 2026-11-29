from __future__ import annotations

import json
import re
from datetime import datetime
from enum import StrEnum
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator


class ArtifactFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    XLSX = "xlsx"
    PPTX = "pptx"
    CSV = "csv"
    TXT = "txt"
    MARKDOWN = "md"
    JSON = "json"
    YAML = "yaml"
    HTML = "html"
    SVG = "svg"
    PNG = "png"
    ZIP = "zip"


class ArtifactStatus(StrEnum):
    COMPLETE = "complete"
    FAILED = "failed"


class CapabilityStatus(StrEnum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    DISABLED = "disabled"
    MISSING_DEPENDENCY = "missing_dependency"
    UNAUTHORIZED = "unauthorized"
    RESOURCE_LIMITED = "resource_limited"


ArtifactId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{24}$")]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10000)]
TableCellText = Annotated[str, StringConstraints(max_length=10000)]
ChartValue = Annotated[float, Field(allow_inf_nan=False)]
ArchiveEntryName = Annotated[str, StringConstraints(min_length=1, max_length=240)]
ArchiveEntryText = Annotated[str, StringConstraints(max_length=1000000)]

_FORMULA_ATOM = r"(?:\$?[A-Z]{1,3}\$?[1-9]\d{0,6}|(?:\d+(?:\.\d*)?|\.\d+))"
_FORMULA_RANGE = rf"{_FORMULA_ATOM}(?:\s*:\s*{_FORMULA_ATOM})?"
_ARITHMETIC_FORMULA = re.compile(rf"^={_FORMULA_ATOM}(?:\s*[+\-*/^]\s*{_FORMULA_ATOM})*$", re.IGNORECASE)
_AGGREGATE_FORMULA = re.compile(
    rf"^=(?:SUM|AVERAGE|MIN|MAX|COUNT|COUNTA)\(\s*{_FORMULA_RANGE}(?:\s*,\s*{_FORMULA_RANGE})*\s*\)$",
    re.IGNORECASE,
)
_CELL_REFERENCE_TOKEN = r"\$?[A-Z]{1,3}\$?[1-9]\d{0,6}"
_CELL_REFERENCE = re.compile(_CELL_REFERENCE_TOKEN, re.IGNORECASE)
_CELL_RANGE = re.compile(rf"({_CELL_REFERENCE_TOKEN})\s*:\s*({_CELL_REFERENCE_TOKEN})", re.IGNORECASE)
_MAX_FORMULA_CELLS = 1000
_MAX_FORMULA_REFERENCE_WORK = 10_000


def _cell_coordinates(reference: str) -> tuple[int, int]:
    match = re.fullmatch(r"\$?([A-Z]{1,3})\$?([1-9]\d{0,6})", reference, re.IGNORECASE)
    if match is None:
        raise ValueError("formula contains an invalid cell reference")
    column = 0
    for letter in match.group(1).upper():
        column = column * 26 + ord(letter) - ord("A") + 1
    return int(match.group(2)), column


def _formula_reference_work(formula: str) -> tuple[int, list[tuple[int, int]]]:
    ranges = list(_CELL_RANGE.finditer(formula))
    covered_endpoints: set[tuple[int, int]] = set()
    total = 0
    references: list[tuple[int, int]] = []
    for match in ranges:
        first = _cell_coordinates(match.group(1))
        last = _cell_coordinates(match.group(2))
        top, bottom = sorted((first[0], last[0]))
        left, right = sorted((first[1], last[1]))
        total += (bottom - top + 1) * (right - left + 1)
        references.extend((first, last))
        covered_endpoints.update((match.start(1), match.end(1)))
        covered_endpoints.update((match.start(2), match.end(2)))
    for match in _CELL_REFERENCE.finditer(formula):
        if (match.start(), match.end()) in covered_endpoints:
            continue
        references.append(_cell_coordinates(match.group()))
        total += 1
    return total, references


def _xlsx_data_rows(data: dict[str, object] | list[object]) -> tuple[list[str], list[list[object]]]:
    if isinstance(data, dict):
        return ["Key", "Value"], [[key, value] for key, value in data.items()]
    if data and all(isinstance(item, dict) for item in data):
        columns = list(dict.fromkeys(key for item in data for key in item))
        return columns, [[item.get(key) for key in columns] for item in data]
    return ["Value"], [[value] for value in data]


def _xlsx_cell_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if value is None or isinstance(value, (bool, int, float)):
        return "" if value is None else str(value)
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class FormulaCell(BaseModel):
    """A deliberately small, data-only subset of formulas for generated XLSX cells."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["formula"] = "formula"
    formula: str = Field(min_length=2, max_length=512)

    @field_validator("formula")
    @classmethod
    def validate_formula(cls, value: str) -> str:
        formula = value.strip()
        if not (_ARITHMETIC_FORMULA.fullmatch(formula) or _AGGREGATE_FORMULA.fullmatch(formula)):
            raise ValueError(
                "formula must use cell references, numbers, arithmetic, or SUM/AVERAGE/MIN/MAX/COUNT/COUNTA"
            )
        return formula


CellValue = Union[FormulaCell, TableCellText, int, Annotated[float, Field(allow_inf_nan=False)], bool, None]


class TextBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    type: Literal["heading", "paragraph", "bullet", "caption"]
    text: ShortText


class TableBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["table"] = "table"
    columns: list[ShortText] = Field(min_length=1, max_length=50)
    rows: list[list[CellValue]] = Field(max_length=5000)

    @model_validator(mode="after")
    def require_rectangular_rows(self) -> "TableBlock":
        if any(len(row) != len(self.columns) for row in self.rows):
            raise ValueError("table rows must match the number of columns")
        return self


class ImageBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["image"] = "image"
    source_artifact_id: ArtifactId
    alt_text: str = Field(default="", max_length=500)


class ChartBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    type: Literal["chart"] = "chart"
    chart_type: Literal["bar", "line", "pie"]
    labels: list[ShortText] = Field(min_length=1, max_length=500)
    series: dict[ShortText, list[ChartValue]] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def require_matching_chart_values(self) -> "ChartBlock":
        if any(len(values) != len(self.labels) for values in self.series.values()):
            raise ValueError("each chart series must match the label count")
        return self


class DiagramBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    type: Literal["diagram"] = "diagram"
    syntax: Literal["flowchart", "sequence", "graph"] = "flowchart"
    source: str = Field(min_length=1, max_length=20000)


ArtifactBlock = Annotated[
    Union[TextBlock, TableBlock, ImageBlock, ChartBlock, DiagramBlock],
    Field(discriminator="type"),
]


class ArtifactSpec(BaseModel):
    """Strict, data-only request accepted by the artifact renderers."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    format: ArtifactFormat
    kind: str = Field(default="document", min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    title: str = Field(default="Untitled artifact", min_length=1, max_length=240)
    filename: str | None = Field(default=None, max_length=180)
    page_size: Literal["A4", "A5", "A6", "Letter", "Legal"] | None = None
    page_width_mm: float | None = Field(default=None, ge=20, le=2000, allow_inf_nan=False)
    page_height_mm: float | None = Field(default=None, ge=20, le=2000, allow_inf_nan=False)
    orientation: Literal["portrait", "landscape"] = "portrait"
    copies: int = Field(default=1, ge=1, le=20)
    content: list[ArtifactBlock] = Field(default_factory=list, max_length=500)
    data: dict[str, object] | list[object] | None = None
    archive_entries: dict[ArchiveEntryName, ArchiveEntryText] = Field(default_factory=dict, max_length=100)
    source_artifact_ids: list[ArtifactId] = Field(default_factory=list, max_length=32)
    template_artifact_id: ArtifactId | None = None
    preferences: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=32)
    citations: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def require_both_page_dimensions(self) -> "ArtifactSpec":
        if (self.page_width_mm is None) != (self.page_height_mm is None):
            raise ValueError("custom page geometry requires both width and height")
        if self.page_size is not None and self.page_width_mm is not None:
            raise ValueError("choose a named page size or custom dimensions, not both")
        if self.copies > 1 and self.kind != "shipping_label":
            raise ValueError("multiple copies are only supported for shipping labels")
        total_cells = 0
        total_characters = len(self.title)
        for block in self.content:
            if isinstance(block, TextBlock):
                total_characters += len(block.text)
            elif isinstance(block, TableBlock):
                total_cells += len(block.columns) * (len(block.rows) + 1)
                total_characters += sum(len(str(value)) for value in block.columns)
                total_characters += sum(len(str(value)) for row in block.rows for value in row if value is not None)
            elif isinstance(block, ChartBlock):
                total_cells += len(block.labels) * max(1, len(block.series))
                total_characters += sum(len(label) for label in block.labels)
                total_characters += sum(len(name) for name in block.series)
            elif isinstance(block, DiagramBlock):
                total_characters += len(block.source)
            elif isinstance(block, ImageBlock):
                total_characters += len(block.alt_text)
        if total_cells > 100_000:
            raise ValueError("artifact tables and charts exceed the total cell limit")
        if total_characters > 1_000_000:
            raise ValueError("artifact content exceeds the 1 MB text limit")
        formula_cells = [
            value
            for block in self.content
            if isinstance(block, TableBlock)
            for row in block.rows
            for value in row
            if isinstance(value, FormulaCell)
        ]
        if formula_cells and self.format != ArtifactFormat.XLSX:
            raise ValueError("typed formula cells are only supported in XLSX artifacts")
        if formula_cells and self.template_artifact_id:
            raise ValueError("typed formula cells cannot be combined with an XLSX template")
        if formula_cells:
            if len(formula_cells) > _MAX_FORMULA_CELLS:
                raise ValueError(f"formula count exceeds the {_MAX_FORMULA_CELLS}-cell limit")
            sheet_row = 1
            max_table_row = 0
            max_table_column = 0
            for block in self.content:
                if isinstance(block, TableBlock):
                    max_table_row = sheet_row + len(block.rows)
                    max_table_column = max(max_table_column, len(block.columns))
                    sheet_row = max_table_row + 2
            reference_work = 0
            for formula_cell in formula_cells:
                work, references = _formula_reference_work(formula_cell.formula)
                reference_work += work
                for row, column in references:
                    if row > max_table_row or column > max_table_column:
                        raise ValueError("formula references must stay within the generated table bounds")
            if reference_work > _MAX_FORMULA_REFERENCE_WORK:
                raise ValueError(
                    f"formula range work exceeds the {_MAX_FORMULA_REFERENCE_WORK}-cell limit"
                )
        chart_blocks = [block for block in self.content if isinstance(block, ChartBlock)]
        if chart_blocks and self.format in {ArtifactFormat.PDF, ArtifactFormat.HTML, ArtifactFormat.SVG}:
            raise ValueError(f"chart blocks are not supported in {self.format.value.upper()} output")
        if self.format == ArtifactFormat.SVG and any(isinstance(block, TableBlock) for block in self.content):
            raise ValueError("SVG output does not support table blocks; use CSV, XLSX, or HTML")
        if self.format == ArtifactFormat.PNG:
            if chart_blocks and (len(chart_blocks) != 1 or len(self.content) != 1):
                raise ValueError("PNG chart output requires exactly one chart block and no other content")
            if chart_blocks and len(chart_blocks[0].labels) > 40:
                raise ValueError("PNG chart output supports at most 40 categories for readable labels")
            if chart_blocks and chart_blocks[0].chart_type == "pie" and len(chart_blocks[0].series) != 1:
                raise ValueError("PNG pie charts support exactly one data series")
            if not chart_blocks and any(not isinstance(block, TextBlock) for block in self.content):
                raise ValueError("PNG text output supports text blocks only")
        if self.format == ArtifactFormat.PPTX:
            for block in self.content:
                if isinstance(block, TableBlock):
                    if len(block.columns) > 8:
                        raise ValueError("PPTX tables support at most 8 columns; use XLSX for wider tables")
                    if any(len(column) > 80 for column in block.columns):
                        raise ValueError("PPTX table headings must be at most 80 characters")
                    if any(len(_xlsx_cell_text(value)) > 160 for row in block.rows for value in row):
                        raise ValueError("PPTX table cells must be at most 160 characters to remain readable")
                elif isinstance(block, ChartBlock):
                    if len(block.labels) > 30 or any(len(label) > 60 for label in block.labels):
                        raise ValueError("PPTX charts support at most 30 categories with labels up to 60 characters")
                    if len(block.series) > 6:
                        raise ValueError("PPTX charts support at most 6 data series")
                    if block.chart_type == "pie" and len(block.series) != 1:
                        raise ValueError("PPTX pie charts support exactly one data series")
        if sum(len(value.encode("utf-8")) for value in self.archive_entries.values()) > 5 * 1024 * 1024:
            raise ValueError("archive entries exceed the total uncompressed content limit")
        for name in self.archive_entries:
            posix = PurePosixPath(name)
            windows = PureWindowsPath(name)
            if "\\" in name or posix.is_absolute() or windows.is_absolute() or windows.drive:
                raise ValueError("archive entry path must be relative and use forward slashes")
            if any(part in {".", ".."} for part in posix.parts):
                raise ValueError("archive entry path contains an unsafe path component")
        if self.data is not None:
            try:
                encoded = json.dumps(self.data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            except (TypeError, ValueError) as exc:
                raise ValueError("artifact data must contain only finite JSON values") from exc
            if len(encoded.encode("utf-8")) > 1_000_000:
                raise ValueError("artifact data exceeds the 1 MB limit")
            if self.format not in {ArtifactFormat.JSON, ArtifactFormat.YAML, ArtifactFormat.XLSX} and not (
                self.format == ArtifactFormat.DOCX and self.template_artifact_id
            ):
                raise ValueError("structured data is unsupported for this format; use JSON, YAML, XLSX, or a DOCX template")
            if self.format == ArtifactFormat.XLSX:
                columns, rows = _xlsx_data_rows(self.data)
                if len(columns) > 50:
                    raise ValueError("XLSX structured data supports at most 50 columns")
                if len(rows) > 5000:
                    raise ValueError("XLSX structured data supports at most 5,000 rows")
                if len(columns) * (len(rows) + 1) > 100_000:
                    raise ValueError("XLSX structured data exceeds the 100,000-cell limit")
                if any(len(_xlsx_cell_text(value)) > 32_767 for value in columns) or any(
                    len(_xlsx_cell_text(value)) > 32_767 for row in rows for value in row
                ):
                    raise ValueError("XLSX cell values must be at most 32,767 characters")
        return self


class ArtifactRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: ArtifactId
    filename: str
    format: ArtifactFormat
    mime_type: str
    size_bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    created_at: datetime
    conversation_id: str
    turn_id: str
    parent_id: ArtifactId | None = None
    version: int = Field(default=1, ge=1)
    status: ArtifactStatus = ArtifactStatus.COMPLETE
    renderer: str | None = None
    renderer_version: str | None = None
    validation: dict[str, object] = Field(default_factory=dict)


class ArtifactCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid")

    formats: dict[ArtifactFormat, CapabilityStatus] = Field(default_factory=dict)
    operations: dict[str, CapabilityStatus] = Field(default_factory=dict)
    max_artifact_bytes: int = Field(default=100 * 1024 * 1024, ge=1)
    max_queue_depth: int = Field(default=1, ge=1)
