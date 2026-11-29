from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from artifacts.models import ArtifactSpec
from artifacts.renderers import RenderedArtifact
from artifacts.validation import ArtifactValidationError, validate_artifact


@pytest.mark.parametrize("fmt", ["json", "yaml", "zip"])
def test_validator_rejects_malformed_structured_files(tmp_path: Path, fmt: str) -> None:
    path = tmp_path / f"broken.{fmt}"
    payload = b"key: [unterminated" if fmt == "yaml" else b"not a valid structured artifact"
    path.write_bytes(payload)
    spec = ArtifactSpec(format=fmt, title="Broken")
    rendered = RenderedArtifact(path=path, format=fmt, mime_type="application/octet-stream", metadata={})

    with pytest.raises(ArtifactValidationError):
        validate_artifact(rendered, spec)


@pytest.mark.parametrize(
    ("fmt", "mime_type", "payload"),
    [
        ("html", "text/html; charset=utf-8", b'<html><img src="http://127.0.0.1/private"></html>'),
        ("svg", "image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg"><image href="file:///etc/passwd"/></svg>'),
        ("svg", "image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg"><image href="https://example.com/x.png"/></svg>'),
        ("svg", "image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg"><style>rect{fill:url(file:///etc/passwd)}</style></svg>'),
    ],
)
def test_validator_rejects_external_html_or_svg_resources(
    tmp_path: Path, fmt: str, mime_type: str, payload: bytes
) -> None:
    path = tmp_path / f"unsafe.{fmt}"
    path.write_bytes(payload)
    rendered = RenderedArtifact(path=path, format=fmt, mime_type=mime_type, metadata={})

    with pytest.raises(ArtifactValidationError, match="resource|URL|external"):
        validate_artifact(rendered, ArtifactSpec(format=fmt, title="Unsafe"))


def test_artifact_spec_rejects_custom_page_dimensions_above_limit() -> None:
    with pytest.raises(ValidationError):
        ArtifactSpec(format="pdf", page_width_mm=3000, page_height_mm=150)


def test_artifact_spec_rejects_unsupported_format() -> None:
    with pytest.raises(ValidationError):
        ArtifactSpec(format="exe")


def test_artifact_spec_rejects_zip_entry_path_traversal() -> None:
    with pytest.raises(ValidationError, match="archive|path|entry"):
        ArtifactSpec(format="zip", archive_entries={"../../escaped.txt": "no"})


def test_artifact_spec_rejects_nonfinite_chart_values() -> None:
    with pytest.raises(ValidationError):
        ArtifactSpec(
            format="png",
            content=[{"type": "chart", "chart_type": "bar", "labels": ["A"], "series": {"Count": [float("nan")]}}],
        )


def test_artifact_spec_rejects_nonfinite_table_numbers() -> None:
    with pytest.raises(ValidationError):
        ArtifactSpec(format="csv", content=[{"type": "table", "columns": ["Value"], "rows": [[float("inf")]]}])


def test_csv_and_xlsx_text_cells_are_safe_from_formula_injection(tmp_path: Path) -> None:
    csv_spec = ArtifactSpec(
        format="csv",
        content=[{"type": "table", "columns": ["Value"], "rows": [["=1+1"]]}],
    )
    xlsx_spec = ArtifactSpec(
        format="xlsx",
        content=[{"type": "table", "columns": ["Value"], "rows": [["=1+1"]]}],
    )
    from artifacts.renderers import render_artifact

    csv_output = render_artifact(csv_spec, temp_dir=tmp_path)
    xlsx_output = render_artifact(xlsx_spec, temp_dir=tmp_path)
    from openpyxl import load_workbook

    workbook = load_workbook(xlsx_output.path, data_only=False)

    assert csv_output.path.read_text(encoding="utf-8").splitlines()[1].startswith("'=")
    assert workbook.active["A2"].data_type == "s"
    assert workbook.active["A2"].value == "'=1+1"


def test_xlsx_typed_formula_cells_are_written_and_marked_for_recalculation(tmp_path: Path) -> None:
    from artifacts.renderers import render_artifact
    from openpyxl import load_workbook

    spec = ArtifactSpec(
        format="xlsx",
        content=[
            {
                "type": "table",
                "columns": ["Item", "Amount"],
                "rows": [["A", 10], ["B", 15], ["Total", {"type": "formula", "formula": "=SUM(B2:B3)"}]],
            }
        ],
    )

    rendered = render_artifact(spec, temp_dir=tmp_path)
    formula_book = load_workbook(rendered.path, data_only=False)
    cached_book = load_workbook(rendered.path, data_only=True)
    validation = validate_artifact(rendered, spec)

    assert formula_book.active["B4"].value == "=SUM(B2:B3)"
    assert cached_book.active["B4"].value == "#N/A"
    assert rendered.metadata["formula_count"] == 1
    assert validation["formula_count"] == 1
    assert validation["formula_calculation"] == "recalculate_on_open; cached_result_unverified"
    formula_book.close()
    cached_book.close()


def test_xlsx_preserves_large_integer_values_as_exact_text(tmp_path: Path) -> None:
    from artifacts.renderers import render_artifact
    from openpyxl import load_workbook

    exact_value = 9_007_199_254_740_993
    spec = ArtifactSpec(
        format="xlsx",
        content=[{"type": "table", "columns": ["Identifier"], "rows": [[exact_value]]}],
    )

    rendered = render_artifact(spec, temp_dir=tmp_path)
    workbook = load_workbook(rendered.path, data_only=False)
    cell = workbook.active["A2"]

    assert cell.data_type == "s"
    assert cell.value == str(exact_value)
    workbook.close()


@pytest.mark.parametrize(
    "formula",
    [
        '=HYPERLINK("https://example.test")',
        "=SUM([external.xlsx]Sheet1!A1:A2)",
        "=WEBSERVICE(A1)",
        "=A1+",
        "=SUM(A1:XFD1048576)",
    ],
)
def test_formula_cells_reject_external_unsupported_or_malformed_formulas(formula: str) -> None:
    with pytest.raises(ValidationError):
        ArtifactSpec(
            format="xlsx",
            content=[{"type": "table", "columns": ["Result"], "rows": [[{"type": "formula", "formula": formula}]]}],
        )


def test_typed_formula_cells_are_rejected_outside_xlsx() -> None:
    with pytest.raises(ValidationError):
        ArtifactSpec(
            format="csv",
            content=[{"type": "table", "columns": ["Result"], "rows": [[{"type": "formula", "formula": "=SUM(A1:A2)"}]]}],
        )


def test_xlsx_structured_data_rejects_oversized_tables_and_excel_cells() -> None:
    with pytest.raises(ValidationError, match="column|cell|XLSX"):
        ArtifactSpec(format="xlsx", data=[{f"column_{index}": index for index in range(51)}])

    with pytest.raises(ValidationError, match="cell|32,767|XLSX"):
        ArtifactSpec(format="xlsx", data={"value": "x" * 32_768})


def test_pptx_rejects_tables_and_charts_that_cannot_fit_readably() -> None:
    with pytest.raises(ValidationError, match="PPTX|column"):
        ArtifactSpec(
            format="pptx",
            content=[{"type": "table", "columns": [f"C{index}" for index in range(9)], "rows": []}],
        )
    with pytest.raises(ValidationError, match="PPTX|categories|labels"):
        ArtifactSpec(
            format="pptx",
            content=[{
                "type": "chart",
                "chart_type": "bar",
                "labels": [f"Category {index}" for index in range(31)],
                "series": {"Count": list(range(31))},
            }],
        )


def test_png_pie_chart_rejects_unsupported_multiple_series() -> None:
    with pytest.raises(ValidationError, match="PNG pie charts.*one data series"):
        ArtifactSpec(
            format="png",
            content=[{
                "type": "chart",
                "chart_type": "pie",
                "labels": ["A", "B"],
                "series": {"First": [1, 2], "Second": [3, 4]},
            }],
        )


def test_formula_range_work_is_bounded_even_within_a_large_table() -> None:
    from artifacts.models import FormulaCell

    columns = [f"C{index}" for index in range(26)]
    rows = [[0 for _ in columns] for _ in range(999)]
    rows.append([0 for _ in range(25)] + [{"type": "formula", "formula": "=SUM(A1:Z1000)"}])

    with pytest.raises(ValidationError, match="formula.*limit|formula.*range"):
        ArtifactSpec(format="xlsx", content=[{"type": "table", "columns": columns, "rows": rows}])

    assert FormulaCell(formula="=SUM(A1:A4)")


def test_formula_references_must_stay_within_the_generated_table() -> None:
    with pytest.raises(ValidationError, match="formula.*table|formula.*bounds"):
        ArtifactSpec(
            format="xlsx",
            content=[{
                "type": "table",
                "columns": ["Result"],
                "rows": [[{"type": "formula", "formula": "=SUM(A1:XFD1048576)"}]],
            }],
        )


def test_csv_validator_accepts_typed_negative_numeric_values(tmp_path: Path) -> None:
    from artifacts.renderers import render_artifact

    spec = ArtifactSpec(format="csv", content=[{"type": "table", "columns": ["Balance"], "rows": [[-12.5]]}])
    rendered = render_artifact(spec, temp_dir=tmp_path)

    result = validate_artifact(rendered, spec)

    assert result["valid"] is True


def test_validator_rejects_invalid_renderer_output(tmp_path: Path) -> None:
    path = tmp_path / "wrong.pdf"
    path.write_bytes(b"not pdf")
    rendered = RenderedArtifact(path=path, format="pdf", mime_type="text/plain", metadata={})

    with pytest.raises(ArtifactValidationError):
        validate_artifact(rendered, ArtifactSpec(format="pdf", title="Expected PDF"))


def test_validator_rejects_tampered_zip_with_traversal_entry(tmp_path: Path) -> None:
    archive_buffer = io.BytesIO()
    with zipfile.ZipFile(archive_buffer, "w") as archive:
        archive.writestr("../../outside.txt", "escaped")
    path = tmp_path / "traversal.zip"
    path.write_bytes(archive_buffer.getvalue())
    rendered = RenderedArtifact(path=path, format="zip", mime_type="application/zip", metadata={})

    with pytest.raises(ArtifactValidationError, match="path|entry|unsafe"):
        validate_artifact(rendered, ArtifactSpec(format="zip", title="Unsafe ZIP"))
