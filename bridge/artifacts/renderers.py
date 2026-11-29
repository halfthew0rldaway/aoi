from __future__ import annotations

import csv
import html
import json
import math
import os
import secrets
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from .models import ArtifactFormat, ArtifactSpec, ChartBlock, FormulaCell, TableBlock, TextBlock

MAX_ARCHIVE_ENTRIES = 100
MAX_ARCHIVE_BYTES = 5 * 1024 * 1024

MIME_TYPES: dict[ArtifactFormat, str] = {
    ArtifactFormat.PDF: "application/pdf",
    ArtifactFormat.DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ArtifactFormat.XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ArtifactFormat.PPTX: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ArtifactFormat.CSV: "text/csv; charset=utf-8",
    ArtifactFormat.TXT: "text/plain; charset=utf-8",
    ArtifactFormat.MARKDOWN: "text/markdown; charset=utf-8",
    ArtifactFormat.JSON: "application/json; charset=utf-8",
    ArtifactFormat.YAML: "application/yaml; charset=utf-8",
    ArtifactFormat.HTML: "text/html; charset=utf-8",
    ArtifactFormat.SVG: "image/svg+xml",
    ArtifactFormat.PNG: "image/png",
    ArtifactFormat.ZIP: "application/zip",
}


class ArtifactRendererUnavailable(RuntimeError):
    """Raised when the requested output format has no installed renderer."""


class ArtifactRenderError(RuntimeError):
    """Raised when an artifact spec cannot be rendered safely."""


@dataclass(frozen=True)
class RenderedArtifact:
    path: Path
    mime_type: str
    format: str
    metadata: dict[str, object]


def render_artifact(
    spec: ArtifactSpec,
    *,
    temp_dir: Path,
    template_path: Path | None = None,
) -> RenderedArtifact:
    """Render a validated data-only specification to a temporary native file."""
    temp_dir = Path(temp_dir)
    if temp_dir.exists() and temp_dir.is_symlink():
        raise ArtifactRenderError("renderer staging directory cannot be a symbolic link")
    temp_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if temp_dir.is_symlink() or not temp_dir.is_dir():
        raise ArtifactRenderError("renderer staging directory must be a private directory")
    suffix = f".{spec.format.value}"
    output_path = temp_dir / f"artifact-{secrets.token_hex(8)}{suffix}"
    metadata: dict[str, object] = {"renderer": _renderer_name(spec.format)}

    try:
        if spec.format == ArtifactFormat.PDF:
            from .pdf import render_pdf

            rendered = render_pdf(spec, output_path)
        elif spec.format in {ArtifactFormat.TXT, ArtifactFormat.MARKDOWN}:
            _write_text(spec, output_path)
            rendered = _result(spec, output_path, metadata)
        elif spec.format == ArtifactFormat.CSV:
            _write_csv(spec, output_path)
            rendered = _result(spec, output_path, metadata)
        elif spec.format == ArtifactFormat.JSON:
            _write_json(spec, output_path)
            rendered = _result(spec, output_path, metadata)
        elif spec.format == ArtifactFormat.YAML:
            _write_yaml(spec, output_path)
            rendered = _result(spec, output_path, metadata)
        elif spec.format == ArtifactFormat.HTML:
            _write_html(spec, output_path)
            rendered = _result(spec, output_path, metadata)
        elif spec.format == ArtifactFormat.SVG:
            _write_svg(spec, output_path)
            rendered = _result(spec, output_path, metadata)
        elif spec.format == ArtifactFormat.PNG:
            _write_png(spec, output_path)
            rendered = _result(spec, output_path, metadata)
        elif spec.format == ArtifactFormat.ZIP:
            _write_zip(spec, output_path)
            rendered = _result(spec, output_path, metadata)
        elif spec.format == ArtifactFormat.DOCX:
            _write_docx(spec, output_path, template_path=template_path)
            rendered = _result(spec, output_path, metadata)
        elif spec.format == ArtifactFormat.XLSX:
            formula_count = _write_xlsx(spec, output_path, template_path=template_path)
            if formula_count:
                metadata.update(
                    {
                        "formula_count": formula_count,
                        "formula_calculation": "recalculate_on_open; cached_result_unverified",
                    }
                )
            rendered = _result(spec, output_path, metadata)
        elif spec.format == ArtifactFormat.PPTX:
            _write_pptx(spec, output_path, template_path=template_path)
            rendered = _result(spec, output_path, metadata)
        else:
            raise ArtifactRendererUnavailable(f"no renderer is registered for {spec.format.value}")
    except ModuleNotFoundError as exc:
        output_path.unlink(missing_ok=True)
        raise ArtifactRendererUnavailable(
            f"{spec.format.value} output requires the optional dependency '{exc.name}'"
        ) from exc
    except Exception:
        output_path.unlink(missing_ok=True)
        raise

    if not rendered.path.is_file() or rendered.path.stat().st_size == 0:
        rendered.path.unlink(missing_ok=True)
        raise ArtifactRenderError("renderer did not produce a non-empty regular file")
    return rendered


def _renderer_name(file_format: ArtifactFormat) -> str:
    if file_format == ArtifactFormat.PDF:
        return "reportlab"
    if file_format == ArtifactFormat.DOCX:
        return "python-docx"
    if file_format == ArtifactFormat.XLSX:
        return "xlsxwriter"
    if file_format == ArtifactFormat.PPTX:
        return "python-pptx"
    if file_format == ArtifactFormat.PNG:
        return "matplotlib"
    if file_format == ArtifactFormat.YAML:
        return "pyyaml"
    if file_format in {ArtifactFormat.HTML, ArtifactFormat.SVG}:
        return "structured-markup"
    return "python-standard-library"


def _result(spec: ArtifactSpec, path: Path, metadata: dict[str, object]) -> RenderedArtifact:
    return RenderedArtifact(
        path=path,
        mime_type=MIME_TYPES[spec.format],
        format=spec.format.value,
        metadata=metadata,
    )


def _block_text(block: TextBlock) -> str:
    return block.text


def _plain_text_content(spec: ArtifactSpec) -> str:
    lines: list[str] = []
    for block in spec.content:
        if isinstance(block, TextBlock):
            if spec.format == ArtifactFormat.MARKDOWN and block.type == "heading":
                lines.append(f"# {block.text}")
            elif block.type == "bullet":
                lines.append(f"- {block.text}" if spec.format == ArtifactFormat.MARKDOWN else f"• {block.text}")
            else:
                lines.append(_block_text(block))
        elif isinstance(block, TableBlock):
            lines.append(" | ".join(block.columns))
            lines.extend(" | ".join("" if value is None else str(value) for value in row) for row in block.rows)
        elif isinstance(block, ChartBlock):
            lines.append(f"{block.chart_type.title()} chart data")
            lines.append("Label | " + " | ".join(block.series))
            lines.extend(
                " | ".join([label, *(str(values[index]) for values in block.series.values())])
                for index, label in enumerate(block.labels)
            )
        elif block.type == "diagram":
            lines.append(block.source)
        elif block.type == "image":
            lines.append(block.alt_text or f"Image {block.source_artifact_id}")
    return "\n\n".join(lines).strip() or spec.title


def _write_text(spec: ArtifactSpec, path: Path) -> None:
    path.write_text(_plain_text_content(spec), encoding="utf-8", newline="\n")


def _safe_spreadsheet_text(value: str) -> str:
    stripped = value.lstrip(" \t\r\n")
    if stripped[:1] in {"=", "+", "-", "@"} or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def _table_blocks(spec: ArtifactSpec) -> list[TableBlock]:
    return [block for block in spec.content if isinstance(block, TableBlock)]


def _reject_image_references(spec: ArtifactSpec) -> None:
    if any(block.type == "image" for block in spec.content):
        raise ArtifactRenderError(
            "image references cannot be embedded until their catalogue bytes are resolved"
        )


def _write_csv(spec: ArtifactSpec, path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as file_handle:
        writer = csv.writer(file_handle, lineterminator="\n")
        tables = _table_blocks(spec)
        if len(tables) == 1 and len(spec.content) == 1:
            table = tables[0]
            writer.writerow([_safe_spreadsheet_text(value) for value in table.columns])
            for row in table.rows:
                writer.writerow([_safe_spreadsheet_text(value) if isinstance(value, str) else value for value in row])
            return
        for block in spec.content:
            if isinstance(block, TextBlock):
                writer.writerow(["Text", _safe_spreadsheet_text(block.text)])
            elif isinstance(block, TableBlock):
                writer.writerow([_safe_spreadsheet_text(value) for value in block.columns])
                for row in block.rows:
                    writer.writerow([_safe_spreadsheet_text(value) if isinstance(value, str) else value for value in row])
            elif isinstance(block, ChartBlock):
                writer.writerow([f"{block.chart_type.title()} chart"])
                writer.writerow(["Label", *[_safe_spreadsheet_text(name) for name in block.series]])
                for index, label in enumerate(block.labels):
                    writer.writerow([_safe_spreadsheet_text(label), *[values[index] for values in block.series.values()]])
            elif block.type == "diagram":
                writer.writerow(["Diagram", _safe_spreadsheet_text(block.source)])
            elif block.type == "image":
                writer.writerow(["Image not embedded", block.alt_text or block.source_artifact_id])


def _structured_data(spec: ArtifactSpec) -> dict[str, Any] | list[Any]:
    if spec.data is not None:
        return spec.data
    return {
        "title": spec.title,
        "content": [block.model_dump(mode="json") for block in spec.content],
    }


def _write_json(spec: ArtifactSpec, path: Path) -> None:
    path.write_text(
        json.dumps(_structured_data(spec), ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _write_yaml(spec: ArtifactSpec, path: Path) -> None:
    import yaml

    path.write_text(
        yaml.safe_dump(_structured_data(spec), allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def _html_content(spec: ArtifactSpec) -> str:
    out = ["<!doctype html><html lang=\"id\"><head><meta charset=\"utf-8\"><title>", html.escape(spec.title), "</title>"]
    out.append("<style>body{font:16px/1.5 sans-serif;max-width:900px;margin:3rem auto;padding:0 1.5rem;color:#171717}table{border-collapse:collapse;width:100%}th,td{border:1px solid #aaa;padding:.4rem;text-align:left}</style>")
    out.append("</head><body><h1>")
    out.append(html.escape(spec.title))
    out.append("</h1>")
    for block in spec.content:
        if isinstance(block, TextBlock):
            tag = {"heading": "h2", "paragraph": "p", "bullet": "li", "caption": "small"}[block.type]
            if block.type == "bullet":
                out.append("<ul><li>")
                out.append(html.escape(block.text))
                out.append("</li></ul>")
            else:
                out.append(f"<{tag}>")
                out.append(html.escape(block.text))
                out.append(f"</{tag}>")
        elif isinstance(block, TableBlock):
            out.append("<table><thead><tr>")
            out.extend(f"<th>{html.escape(column)}</th>" for column in block.columns)
            out.append("</tr></thead><tbody>")
            for row in block.rows:
                out.append("<tr>")
                out.extend(f"<td>{html.escape('' if value is None else str(value))}</td>" for value in row)
                out.append("</tr>")
            out.append("</tbody></table>")
        elif block.type == "diagram":
            out.append(f"<pre>{html.escape(block.source)}</pre>")
        elif block.type == "chart":
            out.append(f"<p>{html.escape(block.chart_type.title())}: {html.escape(', '.join(block.labels))}</p>")
        elif block.type == "image":
            out.append(f"<p>{html.escape(block.alt_text or 'Image attachment')}</p>")
    out.append("</body></html>")
    return "".join(out)


def _write_html(spec: ArtifactSpec, path: Path) -> None:
    _reject_image_references(spec)
    path.write_text(_html_content(spec), encoding="utf-8")


def _svg_text(value: str) -> str:
    return html.escape(value, quote=True)


def _write_svg(spec: ArtifactSpec, path: Path) -> None:
    _reject_image_references(spec)
    import textwrap

    width = 960
    elements = ['<rect width="100%" height="100%" fill="#ffffff"/>']
    y = 34

    def add_text_lines(lines: list[str], *, x: int, font_size: int, bold: bool = False, family: str = "sans-serif") -> None:
        nonlocal y
        font_weight = ' font-weight="700"' if bold else ""
        line_height = font_size + 9
        for line in lines:
            elements.append(
                f'<text x="{x}" y="{y + font_size}" font-family="{family}" font-size="{font_size}"{font_weight}>{_svg_text(line)}</text>'
            )
            y += line_height

    title_lines: list[str] = []
    for line in spec.title.splitlines() or [spec.title]:
        title_lines.extend(textwrap.wrap(line, width=72, break_long_words=True, break_on_hyphens=False) or [""])
    add_text_lines(title_lines, x=40, font_size=28, bold=True)
    y += 14

    for block in spec.content:
        if isinstance(block, TextBlock):
            font_size = 21 if block.type == "heading" else 17
            lines: list[str] = []
            for line in block.text.splitlines() or [block.text]:
                lines.extend(textwrap.wrap(line, width=104, break_long_words=True, break_on_hyphens=False) or [""])
            add_text_lines(lines, x=48, font_size=font_size, bold=block.type == "heading")
            y += 14
        elif block.type == "diagram":
            elements.append(f'<desc>{_svg_text(block.source)}</desc>')
            add_text_lines(["Diagram source (Mermaid)"], x=48, font_size=17, bold=True)
            for source_line in block.source.splitlines() or [block.source]:
                lines = textwrap.wrap(source_line, width=104, break_long_words=True, break_on_hyphens=False) or [""]
                node_height = max(34, len(lines) * 22 + 10)
                if y + node_height + 48 > 40_000:
                    raise ArtifactRenderError("SVG content exceeds the supported image dimensions")
                elements.append(
                    f'<rect x="60" y="{y}" width="840" height="{node_height}" rx="7" fill="#f1f5f9" stroke="#334155"/>'
                )
                line_y = y + 22
                for line in lines:
                    elements.append(
                        f'<text x="74" y="{line_y}" font-family="monospace" font-size="14">{_svg_text(line)}</text>'
                    )
                    line_y += 22
                y += node_height + 10
            y += 12
        else:
            raise ArtifactRenderError("SVG output supports text and diagram source blocks only")

    height = max(240, y + 32)
    if height > 40_000:
        raise ArtifactRenderError("SVG content exceeds the supported image dimensions")
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        *elements,
        "</svg>",
    ]
    root = ElementTree.fromstring("".join(svg))
    path.write_bytes(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))


def _write_png(spec: ArtifactSpec, path: Path) -> None:
    _reject_image_references(spec)
    chart = next((block for block in spec.content if isinstance(block, ChartBlock)), None)
    if chart is None:
        import textwrap

        from PIL import Image, ImageDraw, ImageFont

        font_path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
        bold_path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
        try:
            body_font = ImageFont.truetype(str(font_path), 18)
            title_font = ImageFont.truetype(str(bold_path), 26)
        except OSError:
            body_font = ImageFont.load_default()
            title_font = body_font

        title_lines = textwrap.wrap(spec.title, width=65, break_long_words=True) or [""]
        content_lines: list[tuple[str, bool]] = []
        for block in spec.content:
            heading = block.type == "heading"
            for paragraph in block.text.splitlines() or [block.text]:
                wrapped = textwrap.wrap(paragraph, width=110, break_long_words=True, replace_whitespace=False)
                content_lines.extend((line, heading) for line in (wrapped or [""]))
            content_lines.append(("", False))
        line_height = 30
        image_height = max(675, 60 + len(title_lines) * 38 + len(content_lines) * line_height + 40)
        if image_height * 1200 > 40_000_000:
            raise ArtifactRenderError("PNG text content exceeds the supported image dimensions")
        image = Image.new("RGB", (1200, image_height), "white")
        draw = ImageDraw.Draw(image)
        y = 42
        for line in title_lines:
            draw.text((60, y), line, fill="#111827", font=title_font)
            y += 38
        y += 12
        for line, heading in content_lines:
            draw.text((60, y), line, fill="#111827" if heading else "#1f2937", font=title_font if heading else body_font)
            y += line_height
        image.save(path, format="PNG", optimize=True)
        return

    config_dir = path.parent / ".mplconfig"
    config_dir.mkdir(mode=0o700, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(config_dir))
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure, axis = plt.subplots(figsize=(12, 6.75), dpi=100)
    labels = chart.labels
    series = list(chart.series.items())
    if chart.chart_type == "pie":
        name, values = series[0]
        axis.pie(values, labels=labels, autopct="%1.1f%%", colors=["#1c6d73", "#b99345", "#777f84", "#c7d1cd"])
        axis.set_title(f"{spec.title} — {name}")
    else:
        positions = list(range(len(labels)))
        total_series = max(1, len(series))
        bar_width = 0.8 / total_series
        for index, (name, values) in enumerate(series):
            offset = (index - (total_series - 1) / 2) * bar_width
            if chart.chart_type == "bar":
                axis.bar([position + offset for position in positions], values, width=bar_width, label=name)
            else:
                axis.plot(positions, values, marker="o", label=name)
        axis.set_xticks(positions, labels)
        if len(labels) > 8:
            axis.tick_params(axis="x", labelrotation=45)
        axis.set_title(spec.title)
        axis.grid(axis="y", alpha=0.2)
        if total_series > 1:
            axis.legend()
    figure.tight_layout()
    figure.savefig(path, format="png", dpi=100, metadata={"Software": "Friday"})
    plt.close(figure)


def _write_zip(spec: ArtifactSpec, path: Path) -> None:
    if len(spec.archive_entries) > MAX_ARCHIVE_ENTRIES:
        raise ArtifactRenderError("ZIP archive exceeds the entry limit")
    total = sum(len(value.encode("utf-8")) for value in spec.archive_entries.values())
    if total > MAX_ARCHIVE_BYTES:
        raise ArtifactRenderError("ZIP archive exceeds the uncompressed size limit")
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name, value in sorted(spec.archive_entries.items()):
            archive.writestr(name, value.encode("utf-8"))


def _docx_block(document, block) -> None:
    from .models import DiagramBlock

    if isinstance(block, TextBlock):
        if block.type == "heading":
            document.add_heading(block.text, level=1)
        elif block.type == "bullet":
            document.add_paragraph(block.text, style="List Bullet")
        else:
            document.add_paragraph(block.text)
    elif isinstance(block, TableBlock):
        table = document.add_table(rows=1, cols=len(block.columns))
        for cell, heading in zip(table.rows[0].cells, block.columns, strict=True):
            cell.text = heading
        for row in block.rows:
            cells = table.add_row().cells
            for cell, value in zip(cells, row, strict=True):
                cell.text = "" if value is None else str(value)
    elif isinstance(block, ChartBlock):
        document.add_paragraph(f"{block.chart_type.title()} chart data")
        table = document.add_table(rows=1, cols=len(block.series) + 1)
        table.cell(0, 0).text = "Label"
        for series_index, series_name in enumerate(block.series, start=1):
            table.cell(0, series_index).text = series_name
        for row_index, label in enumerate(block.labels):
            cells = table.add_row().cells
            cells[0].text = label
            for series_index, values in enumerate(block.series.values(), start=1):
                cells[series_index].text = str(values[row_index])
    elif isinstance(block, DiagramBlock):
        document.add_paragraph(block.source)


def _template_context(spec: ArtifactSpec) -> dict[str, object]:
    if isinstance(spec.data, dict):
        return spec.data
    if isinstance(spec.data, list):
        return {"items": spec.data}
    return {}


def _write_docx(spec: ArtifactSpec, path: Path, *, template_path: Path | None) -> None:
    _reject_image_references(spec)
    from docx import Document

    if spec.template_artifact_id:
        if template_path is None or not template_path.is_file():
            raise ArtifactRenderError("a catalogue-resolved DOCX template is required")
        from docxtpl import DocxTemplate
        from jinja2 import StrictUndefined
        from jinja2.sandbox import SandboxedEnvironment

        class DataOnlySandbox(SandboxedEnvironment):
            def is_safe_attribute(self, obj, attr, value):
                return False

            def is_safe_callable(self, obj):
                return False

        template = DocxTemplate(str(template_path))
        sandbox = DataOnlySandbox(undefined=StrictUndefined, autoescape=True)
        template.render(_template_context(spec), jinja_env=sandbox)
        template.save(str(path))
        return

    document = Document()
    if spec.title:
        document.add_heading(spec.title, level=0)
    for block in spec.content:
        _docx_block(document, block)
    document.save(path)


def _write_xlsx(spec: ArtifactSpec, path: Path, *, template_path: Path | None) -> int:
    _reject_image_references(spec)
    if spec.template_artifact_id:
        if template_path is None or not template_path.is_file():
            raise ArtifactRenderError("a catalogue-resolved XLSX template is required")
        from openpyxl import load_workbook

        workbook = load_workbook(template_path)
        context = _template_context(spec)
        for sheet in workbook.worksheets:
            for row in sheet.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and "{{" in cell.value:
                        for key, value in context.items():
                            replacement = _safe_spreadsheet_text(value) if isinstance(value, str) else str(value)
                            cell.value = cell.value.replace("{{" + str(key) + "}}", replacement)
        formula_count = sum(
            1
            for sheet in workbook.worksheets
            for row in sheet.iter_rows()
            for cell in row
            if cell.data_type == "f"
        )
        workbook.save(path)
        return formula_count

    import xlsxwriter

    workbook = xlsxwriter.Workbook(str(path), {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False})
    workbook.set_calc_mode("auto")
    title = spec.title[:31] or "Friday"
    sheet = workbook.add_worksheet(title)
    header_format = workbook.add_format({"bold": True, "bg_color": "#D9E5E3", "border": 1})
    workbook.set_properties({"title": spec.title})
    tables = _table_blocks(spec)
    current_row = 0
    formula_count = 0
    for table in tables:
        for column, value in enumerate(table.columns):
            sheet.write_string(current_row, column, _safe_spreadsheet_text(value), header_format)
        current_row += 1
        for row in table.rows:
            for column, value in enumerate(row):
                if isinstance(value, FormulaCell):
                    sheet.write_formula(current_row, column, value.formula, value="#N/A")
                    formula_count += 1
                else:
                    _xlsx_cell(sheet, current_row, column, value)
            current_row += 1
        current_row += 1

    if not tables:
        for block in spec.content:
            if isinstance(block, TextBlock):
                sheet.write_string(current_row, 0, _safe_spreadsheet_text(block.text))
                current_row += 1

    if spec.data is not None:
        has_other_content = bool(spec.content)
        data_sheet = workbook.add_worksheet("Data") if has_other_content else sheet
        if isinstance(spec.data, dict):
            data_columns = ["Key", "Value"]
            data_rows = [[key, value] for key, value in spec.data.items()]
        elif spec.data and all(isinstance(item, dict) for item in spec.data):
            data_columns = list(dict.fromkeys(key for item in spec.data for key in item))
            data_rows = [[item.get(key) for key in data_columns] for item in spec.data]
        else:
            data_columns = ["Value"]
            data_rows = [[value] for value in spec.data]
        if len(data_columns) > 50 or len(data_rows) > 5000:
            raise ArtifactRenderError("XLSX structured data exceeds the 50-column or 5,000-row limit")
        for column, value in enumerate(data_columns):
            data_sheet.write_string(0, column, _safe_spreadsheet_text(str(value)), header_format)
        for row_index, row in enumerate(data_rows, start=1):
            for column, value in enumerate(row):
                if isinstance(value, (dict, list)):
                    value = json.dumps(value, ensure_ascii=False, allow_nan=False)
                _xlsx_cell(data_sheet, row_index, column, value)

    chart_count = 0
    for block in spec.content:
        if not isinstance(block, ChartBlock):
            continue
        chart_count += 1
        chart_type = {"bar": "column", "line": "line", "pie": "pie"}[block.chart_type]
        chart = workbook.add_chart({"type": chart_type})
        chart_data_row = current_row
        sheet.write_string(chart_data_row, 0, "Label")
        for series_index, (series_name, values) in enumerate(block.series.items(), start=1):
            sheet.write_string(chart_data_row, series_index, _safe_spreadsheet_text(series_name))
            for item_index, (label, value) in enumerate(zip(block.labels, values, strict=True), start=1):
                sheet.write_string(chart_data_row + item_index, 0, _safe_spreadsheet_text(label))
                sheet.write_number(chart_data_row + item_index, series_index, value)
            chart.add_series(
                {
                    "name": [title, chart_data_row, series_index],
                    "categories": [title, chart_data_row + 1, 0, chart_data_row + len(block.labels), 0],
                    "values": [title, chart_data_row + 1, series_index, chart_data_row + len(block.labels), series_index],
                }
            )
        chart.set_title({"name": spec.title})
        sheet.insert_chart(1, min(chart_count * 8, 24), chart)
        current_row += len(block.labels) + 3

    sheet.freeze_panes(1, 0)
    sheet.set_column(0, max(1, max((len(table.columns) for table in tables), default=1)) - 1, 22)
    workbook.close()
    return formula_count


def _xlsx_cell(sheet, row: int, column: int, value) -> None:
    if isinstance(value, str):
        sheet.write_string(row, column, _safe_spreadsheet_text(value))
    elif isinstance(value, bool):
        sheet.write_boolean(row, column, value)
    elif isinstance(value, int):
        if abs(value) > 999_999_999_999_999:
            sheet.write_string(row, column, str(value))
        else:
            sheet.write_number(row, column, value)
    elif isinstance(value, float):
        if isinstance(value, float) and not math.isfinite(value):
            raise ArtifactRenderError("spreadsheet numeric values must be finite")
        sheet.write_number(row, column, value)
    elif value is None:
        sheet.write_blank(row, column, None)
    else:
        sheet.write_string(row, column, _safe_spreadsheet_text(str(value)))


def _write_pptx(spec: ArtifactSpec, path: Path, *, template_path: Path | None) -> None:
    _reject_image_references(spec)
    import textwrap

    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches, Pt

    if spec.template_artifact_id and (template_path is None or not template_path.is_file()):
        raise ArtifactRenderError("a catalogue-resolved PPTX template is required")
    presentation = Presentation(str(template_path)) if spec.template_artifact_id else Presentation()
    if not presentation.slide_layouts:
        raise ArtifactRenderError("presentation has no usable slide layout")
    slide_width = presentation.slide_width / Inches(1)
    slide_height = presentation.slide_height / Inches(1)
    if slide_width < 8 or slide_height < 6:
        raise ArtifactRenderError("PPTX slide dimensions must be at least 8 by 6 inches for readable output")
    margin = 0.55
    content_width = slide_width - margin * 2
    bottom = slide_height - 0.4
    title_lines = textwrap.wrap(
        spec.title,
        width=max(30, int(content_width * 72 / (22 * 0.52))),
        break_long_words=True,
        break_on_hyphens=False,
    ) or [""]
    title_height = max(0.48, len(title_lines) * 0.34 + 0.04)
    content_start = max(1.2, 0.25 + title_height + 0.2)
    if content_start >= bottom:
        raise ArtifactRenderError("PPTX title does not fit inside the selected slide dimensions")
    blank_layout = presentation.slide_layouts[6] if len(presentation.slide_layouts) > 6 else presentation.slide_layouts[0]

    def new_slide():
        if len(presentation.slides) >= 100:
            raise ArtifactRenderError("PPTX output exceeds the 100-slide limit")
        slide = presentation.slides.add_slide(blank_layout)
        title_box = slide.shapes.add_textbox(Inches(margin), Inches(0.22), Inches(content_width), Inches(title_height))
        title_box.text_frame.clear()
        title_box.text_frame.word_wrap = True
        title_box.text_frame.margin_left = 0
        title_box.text_frame.margin_right = 0
        title_box.text_frame.margin_top = 0
        title_box.text_frame.margin_bottom = 0
        title_box.text_frame.text = "\n".join(title_lines)
        for paragraph in title_box.text_frame.paragraphs:
            paragraph.font.size = Pt(22)
            paragraph.font.bold = True
            paragraph.space_after = Pt(0)
        return slide, content_start

    slide, top = new_slide()

    def ensure_room(height: float) -> None:
        nonlocal slide, top
        if height > bottom - content_start:
            raise ArtifactRenderError("PPTX content block is too tall to fit on a slide")
        if top + height > bottom:
            slide, top = new_slide()

    def add_text_lines(lines: list[str], *, font_size: int, bold: bool = False) -> None:
        nonlocal slide, top
        if not lines:
            return
        line_height = (font_size * 1.28) / 72
        index = 0
        while index < len(lines):
            remaining = bottom - top - 0.08
            if remaining < line_height:
                slide, top = new_slide()
                remaining = bottom - top - 0.08
            chunk_size = max(1, int(remaining / line_height))
            chunk = lines[index:index + chunk_size]
            height = len(chunk) * line_height + 0.08
            box = slide.shapes.add_textbox(Inches(margin), Inches(top), Inches(content_width), Inches(height))
            frame = box.text_frame
            frame.clear()
            frame.word_wrap = True
            frame.margin_left = Inches(0.03)
            frame.margin_right = Inches(0.03)
            frame.margin_top = Inches(0.02)
            frame.margin_bottom = Inches(0.02)
            frame.text = "\n".join(chunk)
            for paragraph in frame.paragraphs:
                paragraph.font.size = Pt(font_size)
                paragraph.font.bold = bold
                paragraph.space_after = Pt(0)
            top += height + 0.06
            index += len(chunk)

    def wrapped_lines(value: str, width: int) -> list[str]:
        result: list[str] = []
        for line in value.splitlines() or [value]:
            result.extend(
                textwrap.wrap(line, width=width, break_long_words=True, break_on_hyphens=False) or [""]
            )
        return result

    def add_table(block: TableBlock) -> None:
        nonlocal slide, top
        column_count = len(block.columns)
        col_width = content_width / column_count
        cell_char_width = max(8, int((col_width - 0.12) * 72 / (10 * 0.52)))

        def row_height(values) -> float:
            max_lines = max(
                1,
                *(
                    sum(max(1, (len(line) + cell_char_width - 1) // cell_char_width) for line in str(value).splitlines() or [""])
                    for value in values
                ),
            )
            return max(0.3, max_lines * (10 * 1.2 / 72) + 0.08)

        header_height = max(0.36, row_height(block.columns))
        heights = [row_height(row) for row in block.rows]
        if header_height + max(heights, default=0) > bottom - content_start:
            raise ArtifactRenderError("PPTX table row is too tall to fit on a slide")
        if header_height + sum(heights) > bottom - top:
            slide, top = new_slide()

        row_index = 0
        while row_index < len(block.rows) or (not block.rows and row_index == 0):
            available = bottom - top
            if header_height + min(heights[row_index:], default=0) > available:
                slide, top = new_slide()
                available = bottom - top
            end = row_index
            used_height = header_height
            while end < len(block.rows) and used_height + heights[end] <= available:
                used_height += heights[end]
                end += 1
            if block.rows and end == row_index:
                slide, top = new_slide()
                continue
            chunk_rows = block.rows[row_index:end]
            chunk_heights = heights[row_index:end]
            table_shape = slide.shapes.add_table(
                len(chunk_rows) + 1,
                column_count,
                Inches(margin),
                Inches(top),
                Inches(content_width),
                Inches(used_height),
            )
            ppt_table = table_shape.table
            for column, heading in enumerate(block.columns):
                ppt_table.columns[column].width = Inches(col_width)
                cell = ppt_table.cell(0, column)
                cell.text = heading
                cell.text_frame.word_wrap = True
                cell.text_frame.margin_left = Inches(0.04)
                cell.text_frame.margin_right = Inches(0.04)
                for paragraph in cell.text_frame.paragraphs:
                    paragraph.font.size = Pt(10)
                    paragraph.font.bold = True
            ppt_table.rows[0].height = Inches(header_height)
            for local_row, values in enumerate(chunk_rows, start=1):
                ppt_table.rows[local_row].height = Inches(chunk_heights[local_row - 1])
                for column, value in enumerate(values):
                    cell = ppt_table.cell(local_row, column)
                    cell.text = value.formula if isinstance(value, FormulaCell) else "" if value is None else str(value)
                    cell.text_frame.word_wrap = True
                    cell.text_frame.margin_left = Inches(0.04)
                    cell.text_frame.margin_right = Inches(0.04)
                    for paragraph in cell.text_frame.paragraphs:
                        paragraph.font.size = Pt(10)
            top += used_height + 0.12
            if not block.rows:
                break
            row_index = end
            if row_index < len(block.rows):
                slide, top = new_slide()

    for block in spec.content:
        if isinstance(block, TextBlock):
            font_size = 17 if block.type == "heading" else 15
            width = max(30, int(content_width * 72 / (font_size * 0.52)))
            lines = wrapped_lines(block.text, width)
            if block.type == "bullet" and lines:
                lines = ["• " + lines[0], *("  " + line for line in lines[1:])]
            height = max(0.2, len(lines) * (font_size * 1.28 / 72) + 0.08)
            ensure_room(min(height, bottom - content_start))
            add_text_lines(lines, font_size=font_size, bold=block.type == "heading")
        elif isinstance(block, TableBlock):
            add_table(block)
        elif isinstance(block, ChartBlock):
            if top > content_start:
                slide, top = new_slide()
            chart_data = CategoryChartData()
            chart_data.categories = block.labels
            for series_name, values in block.series.items():
                chart_data.add_series(series_name, values)
            chart_type = {
                "bar": XL_CHART_TYPE.COLUMN_CLUSTERED,
                "line": XL_CHART_TYPE.LINE,
                "pie": XL_CHART_TYPE.PIE,
            }[block.chart_type]
            chart_height = min(4.8, bottom - top)
            slide.shapes.add_chart(chart_type, Inches(margin), Inches(top), Inches(content_width), Inches(chart_height), chart_data)
            top += chart_height + 0.12
        elif block.type == "diagram":
            add_text_lines(["Diagram source (Mermaid)"], font_size=13, bold=True)
            add_text_lines(wrapped_lines(block.source, max(30, int(content_width * 72 / (12 * 0.6)))), font_size=12)
    presentation.save(path)
