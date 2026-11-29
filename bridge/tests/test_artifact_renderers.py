from __future__ import annotations

import csv
import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest

from artifacts.models import ArtifactSpec
from artifacts.renderers import ArtifactRenderError, render_artifact


def _render(tmp_path: Path, spec: ArtifactSpec, *, template_path: Path | None = None):
    return render_artifact(spec, temp_dir=tmp_path, template_path=template_path)


def _mm_to_points(mm: float) -> float:
    return mm * 72 / 25.4


def test_dummy_shipping_label_is_printable_and_visibly_non_operational(tmp_path: Path) -> None:
    spec = ArtifactSpec(
        format="pdf",
        kind="shipping_label",
        title="Resi Pengiriman Dummy",
        page_width_mm=100,
        page_height_mm=150,
    )

    rendered = _render(tmp_path, spec)
    from pypdf import PdfReader

    reader = PdfReader(rendered.path)

    assert rendered.path.read_bytes().startswith(b"%PDF-")
    assert len(reader.pages) == 1
    assert float(reader.pages[0].mediabox.width) == pytest.approx(_mm_to_points(100), abs=0.1)
    assert float(reader.pages[0].mediabox.height) == pytest.approx(_mm_to_points(150), abs=0.1)
    fonts = reader.pages[0]["/Resources"]["/Font"].get_object().values()
    assert any(
        "/FontFile2" in font.get_object()["/FontDescriptor"].get_object()
        for font in fonts
        if "/FontDescriptor" in font.get_object()
    )
    visible_text = reader.pages[0].extract_text()
    tracking_id = rendered.metadata["dummy_tracking_id"]
    assert tracking_id.startswith("DUMMY-")
    assert tracking_id in visible_text
    assert rendered.metadata["barcode_payload"] == tracking_id
    assert "SAMPLE / DUMMY — NOT VALID FOR SHIPPING" in visible_text
    assert "PENGIRIM" in visible_text.upper()
    assert "PENERIMA" in visible_text.upper()


@pytest.mark.parametrize(
    ("page_size", "width_points", "height_points"),
    [
        ("A4", 595.276, 841.890),
        ("A5", 419.528, 595.276),
        ("A6", 297.638, 419.528),
        ("Letter", 612.0, 792.0),
        ("Legal", 612.0, 1008.0),
    ],
)
def test_named_paper_sizes_have_expected_pdf_geometry(
    tmp_path: Path, page_size: str, width_points: float, height_points: float
) -> None:
    spec = ArtifactSpec(format="pdf", title="Paper size", page_size=page_size)

    rendered = _render(tmp_path, spec)
    from pypdf import PdfReader

    page = PdfReader(rendered.path).pages[0]

    assert float(page.mediabox.width) == pytest.approx(width_points, abs=0.1)
    assert float(page.mediabox.height) == pytest.approx(height_points, abs=0.1)


@pytest.mark.parametrize("width_mm", [58, 80])
def test_receipt_custom_width_is_preserved(tmp_path: Path, width_mm: int) -> None:
    spec = ArtifactSpec(
        format="pdf",
        kind="receipt",
        page_width_mm=width_mm,
        page_height_mm=180,
        content=[{"type": "paragraph", "text": "Pembelian contoh"}],
    )

    from pypdf import PdfReader

    page = PdfReader(_render(tmp_path, spec).path).pages[0]

    assert float(page.mediabox.width) == pytest.approx(_mm_to_points(width_mm), abs=0.1)
    assert float(page.mediabox.height) == pytest.approx(_mm_to_points(180), abs=0.1)


def test_batch_of_twenty_dummy_labels_is_one_multipage_pdf(tmp_path: Path) -> None:
    spec = ArtifactSpec(format="pdf", kind="shipping_label", page_width_mm=100, page_height_mm=150, copies=20)

    rendered = _render(tmp_path, spec)
    from pypdf import PdfReader

    reader = PdfReader(rendered.path)

    assert len(reader.pages) == 20
    assert all("SAMPLE / DUMMY — NOT VALID FOR SHIPPING" in page.extract_text() for page in reader.pages)
    assert rendered.metadata["label_count"] == 20


def test_pdf_table_preserves_rows_across_multiple_pages(tmp_path: Path) -> None:
    rows = [[f"Row {index:03d}", f"Value {index:03d}"] for index in range(150)]
    spec = ArtifactSpec(
        format="pdf",
        title="Long table",
        content=[{"type": "table", "columns": ["Name", "Value"], "rows": rows}],
    )

    rendered = _render(tmp_path, spec)
    from pypdf import PdfReader

    reader = PdfReader(rendered.path)
    extracted = "\n".join(page.extract_text() or "" for page in reader.pages)

    assert len(reader.pages) > 1
    assert "Row 000" in extracted
    assert "Row 149" in extracted
    assert "Value 149" in extracted


def test_pdf_long_paragraph_flows_across_pages_without_clipping(tmp_path: Path) -> None:
    text = ("This paragraph must remain readable in the exported presentation. " * 140) + "FINAL-PARAGRAPH-MARKER"
    spec = ArtifactSpec(
        format="pdf",
        title="Long paragraph",
        page_size="A6",
        content=[{"type": "paragraph", "text": text}],
    )

    rendered = _render(tmp_path, spec)
    from pypdf import PdfReader

    reader = PdfReader(rendered.path)
    page_text = [page.extract_text() or "" for page in reader.pages]

    assert len(reader.pages) >= 3
    assert all(content.strip() for content in page_text)
    assert "FINAL-PARAGRAPH-MARKER" in page_text[-1]


def test_standard_formats_produce_parseable_files(tmp_path: Path) -> None:
    table = {"type": "table", "columns": ["Item", "Quantity"], "rows": [["Sample", 2]]}
    text = {"type": "paragraph", "text": "Friday artifact sample"}
    specs = [
        ArtifactSpec(format="txt", title="Text", content=[text]),
        ArtifactSpec(format="md", title="Markdown", content=[{"type": "heading", "text": "Notes"}, text]),
        ArtifactSpec(format="json", title="JSON", data={"name": "Bleu", "count": 2}),
        ArtifactSpec(format="yaml", title="YAML", data={"name": "Bleu", "count": 2}),
        ArtifactSpec(format="html", title="HTML", content=[{"type": "paragraph", "text": "<script>alert(1)</script>"}]),
        ArtifactSpec(format="svg", title="SVG", content=[text]),
        ArtifactSpec(format="csv", title="CSV", content=[table]),
        ArtifactSpec(format="zip", title="Archive", archive_entries={"readme.txt": "safe archive"}),
        ArtifactSpec(
            format="png",
            title="Chart",
            content=[{"type": "chart", "chart_type": "bar", "labels": ["A", "B"], "series": {"Count": [1, 2]}}],
        ),
        ArtifactSpec(format="docx", title="Document", content=[text]),
        ArtifactSpec(format="xlsx", title="Workbook", content=[table]),
        ArtifactSpec(format="pptx", title="Slides", content=[text]),
    ]

    outputs = [_render(tmp_path, spec) for spec in specs]

    from docx import Document
    from openpyxl import load_workbook
    from pptx import Presentation
    import yaml

    assert [output.format for output in outputs] == [spec.format.value for spec in specs]
    assert all(output.path.is_file() and output.path.stat().st_size > 0 for output in outputs)
    assert Path(outputs[0].path).read_text(encoding="utf-8").strip() == "Friday artifact sample"
    assert "# Notes" in Path(outputs[1].path).read_text(encoding="utf-8")
    assert json.loads(Path(outputs[2].path).read_text(encoding="utf-8")) == {"name": "Bleu", "count": 2}
    assert yaml.safe_load(Path(outputs[3].path).read_text(encoding="utf-8")) == {"name": "Bleu", "count": 2}
    assert "&lt;script&gt;" in Path(outputs[4].path).read_text(encoding="utf-8")
    svg_root = ElementTree.parse(outputs[5].path).getroot()
    assert svg_root.tag.split("}")[-1] == "svg"
    with Path(outputs[6].path).open(newline="", encoding="utf-8") as csv_file:
        assert list(csv.reader(csv_file)) == [["Item", "Quantity"], ["Sample", "2"]]
    with zipfile.ZipFile(outputs[7].path) as archive:
        assert archive.namelist() == ["readme.txt"]
        assert archive.read("readme.txt") == b"safe archive"
    assert outputs[8].path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert "Friday artifact sample" in " ".join(p.text for p in Document(outputs[9].path).paragraphs)
    workbook = load_workbook(outputs[10].path, data_only=False)
    assert workbook.active["A2"].value == "Sample"
    presentation = Presentation(outputs[11].path)
    assert any(shape.text == "Friday artifact sample" for slide in presentation.slides for shape in slide.shapes if shape.has_text_frame)


def test_xlsx_writes_structured_data_without_dropping_rows_or_fields(tmp_path: Path) -> None:
    from openpyxl import load_workbook

    spec = ArtifactSpec(
        format="xlsx",
        title="Structured data",
        data=[{"name": "Ada", "score": 12}, {"name": "Lin", "score": 18, "team": "North"}],
    )

    rendered = _render(tmp_path, spec)
    workbook = load_workbook(rendered.path, data_only=False)
    sheet = workbook.active

    assert list(sheet.values) == [
        ("name", "score", "team"),
        ("Ada", 12, None),
        ("Lin", 18, "North"),
    ]
    workbook.close()


def test_pptx_paginates_long_text_tables_and_keeps_every_chart_inside_slides(tmp_path: Path) -> None:
    from pptx import Presentation

    long_text = "PPTX-TEXT-START " + ("This text must continue across slides. " * 95) + " PPTX-TEXT-END"
    rows = [[f"PPTX-ROW-{index:02d}", f"Value {index:02d}"] for index in range(16)]
    spec = ArtifactSpec(
        format="pptx",
        title="Multipage presentation",
        content=[
            {"type": "paragraph", "text": long_text},
            {"type": "table", "columns": ["Name", "Value"], "rows": rows},
            {"type": "chart", "chart_type": "bar", "labels": ["Q1", "Q2"], "series": {"Sales": [3, 5]}},
            {"type": "chart", "chart_type": "line", "labels": ["Q1", "Q2"], "series": {"Cost": [2, 4]}},
        ],
    )

    rendered = _render(tmp_path, spec)
    presentation = Presentation(rendered.path)
    texts = [
        shape.text
        for slide in presentation.slides
        for shape in slide.shapes
        if shape.has_text_frame
    ]
    texts.extend(
        cell.text
        for slide in presentation.slides
        for shape in slide.shapes
        if shape.has_table
        for row in shape.table.rows
        for cell in row.cells
    )
    all_text = "\n".join(texts)
    charts = [shape for slide in presentation.slides for shape in slide.shapes if shape.has_chart]

    assert len(presentation.slides) >= 4
    assert "PPTX-TEXT-START" in all_text and "PPTX-TEXT-END" in all_text
    assert all(f"PPTX-ROW-{index:02d}" in all_text for index in range(16))
    assert len(charts) == 2
    for slide in presentation.slides:
        for shape in slide.shapes:
            assert shape.left >= 0
            assert shape.top >= 0
            assert shape.left + shape.width <= presentation.slide_width
            assert shape.top + shape.height <= presentation.slide_height


def test_svg_wraps_long_title_text_and_diagram_lines_without_truncating(tmp_path: Path) -> None:
    long_title = "Long title " * 20
    long_node = "DIAGRAM-NODE-START " + ("preserve every diagram detail " * 12) + " DIAGRAM-NODE-END"
    spec = ArtifactSpec(
        format="svg",
        title=long_title,
        content=[
            {"type": "paragraph", "text": "SVG-TEXT-START " + ("wrap every text block " * 12) + " SVG-TEXT-END"},
            {"type": "diagram", "source": f"flowchart TD\n{long_node}"},
        ],
    )

    rendered = _render(tmp_path, spec)
    root = ElementTree.parse(rendered.path).getroot()
    visible_text = " ".join(element.text or "" for element in root.iter() if element.tag.endswith("text"))
    height = int(root.attrib["height"])

    assert long_title.split()[0] in visible_text
    assert "SVG-TEXT-START" in visible_text and "SVG-TEXT-END" in visible_text
    assert "DIAGRAM-NODE-START" in visible_text and "DIAGRAM-NODE-END" in visible_text
    assert height > 400


def test_uploaded_docx_template_uses_plain_data_context(tmp_path: Path) -> None:
    from docx import Document

    template_path = tmp_path / "trusted-template.docx"
    template = Document()
    template.add_paragraph("Hello {{ name }}")
    template.save(template_path)
    spec = ArtifactSpec(
        format="docx",
        title="Template result",
        template_artifact_id="A" * 24,
        data={"name": "Bleu"},
    )

    from docx import Document

    rendered = _render(tmp_path, spec, template_path=template_path)

    assert "Hello Bleu" in " ".join(paragraph.text for paragraph in Document(rendered.path).paragraphs)


def test_landscape_named_paper_swaps_page_dimensions(tmp_path: Path) -> None:
    spec = ArtifactSpec(format="pdf", page_size="A4", orientation="landscape")

    from pypdf import PdfReader

    page = PdfReader(_render(tmp_path, spec).path).pages[0]

    assert float(page.mediabox.width) == pytest.approx(841.890, abs=0.1)
    assert float(page.mediabox.height) == pytest.approx(595.276, abs=0.1)


def test_pptx_renders_chart_data_as_a_native_chart(tmp_path: Path) -> None:
    from pptx import Presentation

    spec = ArtifactSpec(
        format="pptx",
        title="Quarterly totals",
        content=[{"type": "chart", "chart_type": "bar", "labels": ["Q1", "Q2"], "series": {"Sales": [3, 5]}}],
    )

    presentation = Presentation(_render(tmp_path, spec).path)
    chart_shapes = [shape for slide in presentation.slides for shape in slide.shapes if shape.has_chart]

    assert len(chart_shapes) == 1
    assert chart_shapes[0].chart.series[0].name == "Sales"


def test_pptx_chart_only_deck_uses_one_slide_without_an_empty_title_slide(tmp_path: Path) -> None:
    from pptx import Presentation

    spec = ArtifactSpec(
        format="pptx",
        title="Quarterly totals",
        content=[{"type": "chart", "chart_type": "bar", "labels": ["Q1", "Q2"], "series": {"Sales": [3, 5]}}],
    )

    presentation = Presentation(_render(tmp_path, spec).path)

    assert len(presentation.slides) == 1
    assert any(shape.has_chart for shape in presentation.slides[0].shapes)
    assert any(shape.has_text_frame and shape.text == "Quarterly totals" for shape in presentation.slides[0].shapes)


@pytest.mark.parametrize("file_format", ["pdf", "docx", "xlsx", "pptx", "png", "html", "svg"])
def test_renderer_rejects_image_references_it_cannot_embed(tmp_path: Path, file_format: str) -> None:
    from pydantic import ValidationError

    with pytest.raises((ArtifactRenderError, ValidationError), match="image|embed|support"):
        spec = ArtifactSpec(
            format=file_format,
            title="Image attachment",
            content=[{"type": "image", "source_artifact_id": "A" * 24, "alt_text": "A diagram"}],
        )
        _render(tmp_path, spec)
