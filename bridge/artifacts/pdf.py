from __future__ import annotations

import io
import secrets
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

from .models import ArtifactSpec
from .renderers import ArtifactRenderError, RenderedArtifact

_FONT_LOCK = threading.Lock()


def _dummy_label_defaults() -> dict[str, str]:
    return {
        "carrier": "LINTAS CONTOH",
        "sender": "Rina Contoh",
        "sender_address": "Jl. Contoh No. 1, Bandung",
        "recipient": "Budi Sampel",
        "recipient_address": "Jl. Simulasi No. 2, Jakarta",
        "date": datetime.now(ZoneInfo("Asia/Jakarta")).strftime("%d-%m-%Y"),
        "service": "REGULER DUMMY",
        "weight": "0,5 kg (contoh)",
        "contents": "Dokumen contoh",
        "warning": "SAMPLE / DUMMY — NOT VALID FOR SHIPPING",
        "footer": "DUMMY — TIDAK TERHUBUNG KE JASA PENGIRIMAN",
    }


def _register_embedded_fonts() -> tuple[str, str]:
    from reportlab import __file__ as reportlab_file
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    regular_name = "AOIVera"
    bold_name = "AOIVeraBold"
    with _FONT_LOCK:
        registered = set(pdfmetrics.getRegisteredFontNames())
        font_dir = __import__("pathlib").Path(reportlab_file).parent / "fonts"
        if regular_name not in registered:
            pdfmetrics.registerFont(TTFont(regular_name, str(font_dir / "Vera.ttf")))
        if bold_name not in registered:
            pdfmetrics.registerFont(TTFont(bold_name, str(font_dir / "VeraBd.ttf")))
    return regular_name, bold_name


def _page_points(spec: ArtifactSpec) -> tuple[float, float]:
    from reportlab.lib.pagesizes import A4, A5, A6, LEGAL, LETTER

    if spec.page_width_mm is not None and spec.page_height_mm is not None:
        return spec.page_width_mm * 72 / 25.4, spec.page_height_mm * 72 / 25.4
    if spec.kind == "shipping_label":
        return 100 * 72 / 25.4, 150 * 72 / 25.4
    named_sizes = {"A4": A4, "A5": A5, "A6": A6, "Letter": LETTER, "Legal": LEGAL}
    width, height = named_sizes.get(spec.page_size or "A4", A4)
    if spec.orientation == "landscape":
        return height, width
    return width, height


def render_pdf(spec: ArtifactSpec, output_path) -> RenderedArtifact:
    from .renderers import _reject_image_references

    _reject_image_references(spec)
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    font_regular, font_bold = _register_embedded_fonts()
    page_size = _page_points(spec)
    pdf = canvas.Canvas(str(output_path), pagesize=page_size, pageCompression=1, invariant=1)
    pdf.setTitle(spec.title)
    pdf.setCreator("Friday Artifact Service")

    tracking_ids: list[str] = []
    label_defaults = _dummy_label_defaults() if spec.kind == "shipping_label" else None
    if spec.kind == "shipping_label":
        assert label_defaults is not None
        for _ in range(spec.copies):
            tracking_id = f"DUMMY-{secrets.token_hex(4).upper()}"
            tracking_ids.append(tracking_id)
            _draw_dummy_label(pdf, page_size, tracking_id, font_regular, font_bold, label_defaults)
            pdf.showPage()
    else:
        _draw_document_page(pdf, page_size, spec, font_regular, font_bold, colors, mm, A4)
        pdf.showPage()
    pdf.save()

    metadata: dict[str, object] = {
        "page_count": spec.copies if spec.kind == "shipping_label" else 1,
        "page_size_points": [round(page_size[0], 4), round(page_size[1], 4)],
        "page_size_mm": [round(page_size[0] * 25.4 / 72, 4), round(page_size[1] * 25.4 / 72, 4)],
    }
    if tracking_ids:
        metadata.update(
            {
                "dummy_tracking_id": tracking_ids[0],
                "dummy_tracking_ids": tracking_ids,
                "barcode_payload": tracking_ids[0],
                "label_count": len(tracking_ids),
                "dummy_label_defaults": label_defaults,
            }
        )
    return RenderedArtifact(path=output_path, mime_type="application/pdf", format="pdf", metadata=metadata)


def _draw_dummy_label(
    pdf, page_size, tracking_id: str, font_regular: str, font_bold: str, defaults: dict[str, str]
) -> None:
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from barcode import Code128
    from barcode.writer import ImageWriter

    width, height = page_size
    margin = 5 * mm
    black = (0.08, 0.08, 0.08)
    pdf.setFillColorRGB(*black)

    pdf.setFont(font_bold, 11)
    pdf.drawString(margin, height - 11 * mm, defaults["carrier"])
    pdf.setFont(font_regular, 6.5)
    pdf.drawRightString(width - margin, height - 11 * mm, "RESI SIMULASI")
    pdf.setStrokeColorRGB(*black)
    pdf.setLineWidth(0.7)
    pdf.line(margin, height - 14 * mm, width - margin, height - 14 * mm)

    band_y = height - 25 * mm
    pdf.rect(margin, band_y, width - 2 * margin, 8 * mm, fill=0, stroke=1)
    pdf.setFont(font_bold, 7.1)
    pdf.drawCentredString(width / 2, band_y + 2.6 * mm, defaults["warning"])

    pdf.setFont(font_regular, 6.2)
    pdf.drawString(margin, height - 33.5 * mm, "NOMOR REFERENSI DUMMY")
    pdf.setFont(font_bold, 13)
    pdf.drawString(margin, height - 41 * mm, tracking_id)

    barcode = Code128(tracking_id, writer=ImageWriter())
    barcode_options = {
        "dpi": 300,
        "module_width": 0.23,
        "module_height": 14.0,
        "quiet_zone": 3.0,
        "font_size": 0,
        "text_distance": 1.0,
        "write_text": False,
    }
    barcode_bytes = io.BytesIO()
    barcode.write(barcode_bytes, options=barcode_options)
    barcode_bytes.seek(0)
    barcode_image = ImageReader(barcode_bytes)
    image_width, image_height = barcode_image.getSize()
    target_height = 18 * mm
    target_width = min(width - 2 * margin, target_height * image_width / image_height)
    pdf.drawImage(
        barcode_image,
        (width - target_width) / 2,
        height - 62 * mm,
        width=target_width,
        height=target_height,
        mask="auto",
    )
    pdf.setFont(font_regular, 6.5)
    pdf.drawCentredString(width / 2, height - 64 * mm, tracking_id)

    current_y = height - 73 * mm
    pdf.setFont(font_bold, 7.2)
    pdf.drawString(margin, current_y, "PENGIRIM")
    current_y -= 5 * mm
    pdf.setFont(font_bold, 8)
    pdf.drawString(margin, current_y, defaults["sender"])
    current_y -= 4 * mm
    pdf.setFont(font_regular, 6.6)
    pdf.drawString(margin, current_y, defaults["sender_address"])

    current_y -= 6 * mm
    pdf.line(margin, current_y, width - margin, current_y)
    current_y -= 6 * mm
    pdf.setFont(font_bold, 7.2)
    pdf.drawString(margin, current_y, "PENERIMA")
    current_y -= 5 * mm
    pdf.setFont(font_bold, 8)
    pdf.drawString(margin, current_y, defaults["recipient"])
    current_y -= 4 * mm
    pdf.setFont(font_regular, 6.6)
    pdf.drawString(margin, current_y, defaults["recipient_address"])

    current_y -= 8 * mm
    pdf.line(margin, current_y, width - margin, current_y)
    current_y -= 6 * mm
    col2 = width / 2 + 2 * mm
    pdf.setFont(font_regular, 6.2)
    pdf.drawString(margin, current_y, "TANGGAL")
    pdf.drawString(col2, current_y, "LAYANAN")
    current_y -= 4 * mm
    pdf.setFont(font_bold, 7.2)
    pdf.drawString(margin, current_y, defaults["date"])
    pdf.drawString(col2, current_y, defaults["service"])
    current_y -= 6 * mm
    pdf.setFont(font_regular, 6.2)
    pdf.drawString(margin, current_y, "BERAT")
    pdf.drawString(col2, current_y, "ISI PAKET")
    current_y -= 4 * mm
    pdf.setFont(font_bold, 7)
    pdf.drawString(margin, current_y, defaults["weight"])
    pdf.drawString(col2, current_y, defaults["contents"])

    pdf.setFont(font_regular, 5.9)
    pdf.drawCentredString(width / 2, margin + 4 * mm, defaults["footer"])


def _draw_document_page(pdf, page_size, spec: ArtifactSpec, font_regular: str, font_bold: str, colors, mm, a4) -> None:
    from reportlab.platypus import Paragraph
    from reportlab.lib.styles import ParagraphStyle

    width, height = page_size
    margin = 16 * mm
    x = margin
    y = height - margin
    max_width = width - 2 * margin
    pdf.setFont(font_bold, 18)
    pdf.drawString(x, y, spec.title[:100])
    y -= 12 * mm
    style = ParagraphStyle("FridayBody", fontName=font_regular, fontSize=10, leading=14, textColor=colors.black)
    for block in spec.content:
        text = None
        if block.type in {"heading", "paragraph", "bullet", "caption"}:
            text = block.text
        elif block.type == "table":
            from reportlab.platypus import Table, TableStyle

            rows = [[str(value) if value is not None else "" for value in block.columns]]
            rows.extend([[str(value) if value is not None else "" for value in row] for row in block.rows])
            table = Table(rows, repeatRows=1, colWidths=max_width / len(block.columns), splitByRow=1)
            table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.black), ("FONTNAME", (0, 0), (-1, 0), font_bold), ("FONTNAME", (0, 1), (-1, -1), font_regular)]))
            pending_tables = [table]
            while pending_tables:
                remaining = pending_tables.pop(0)
                available_height = max(0, y - margin)
                pieces = remaining.split(max_width, available_height)
                if not pieces:
                    if y < height - margin:
                        pdf.showPage()
                        pdf.setPageSize(page_size)
                        y = height - margin
                        pending_tables.insert(0, remaining)
                        continue
                    raise ArtifactRenderError("PDF table contains a row taller than the printable page area")

                piece, *rest = pieces
                _, piece_height = piece.wrap(max_width, available_height)
                if piece_height > available_height + 0.1:
                    raise ArtifactRenderError("PDF table exceeded the available page area")
                piece.drawOn(pdf, x, y - piece_height)
                y -= piece_height
                if rest:
                    pending_tables[0:0] = rest
                if pending_tables:
                    pdf.showPage()
                    pdf.setPageSize(page_size)
                    y = height - margin
                else:
                    y -= 5 * mm
            continue
        elif block.type == "diagram":
            text = block.source.replace("\n", " → ")
        elif block.type == "chart":
            text = f"{block.chart_type.title()} chart: {', '.join(block.labels)}"
        elif block.type == "image":
            text = f"[Image reference: {block.alt_text or block.source_artifact_id}]"
        if text is None:
            continue
        if block.type == "heading":
            style = ParagraphStyle("FridayHeading", fontName=font_bold, fontSize=12, leading=15)
        elif block.type == "caption":
            style = ParagraphStyle("FridayCaption", fontName=font_regular, fontSize=8, leading=10)
        else:
            style = ParagraphStyle("FridayBody", fontName=font_regular, fontSize=10, leading=14)
        para = Paragraph(text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"), style)
        pending_paragraphs = [para]
        while pending_paragraphs:
            remaining = pending_paragraphs.pop(0)
            available_height = max(0, y - margin)
            pieces = remaining.split(max_width, available_height)
            if not pieces:
                if y < height - margin:
                    pdf.showPage()
                    pdf.setPageSize(page_size)
                    y = height - margin
                    pending_paragraphs.insert(0, remaining)
                    continue
                raise ArtifactRenderError("PDF text block contains a line taller than the printable page area")

            piece, *rest = pieces
            _, piece_height = piece.wrap(max_width, available_height)
            if piece_height > available_height + 0.1:
                raise ArtifactRenderError("PDF text block exceeded the available page area")
            piece.drawOn(pdf, x, y - piece_height)
            y -= piece_height
            if rest:
                pending_paragraphs[0:0] = rest
            if pending_paragraphs:
                pdf.showPage()
                pdf.setPageSize(page_size)
                y = height - margin
            else:
                y -= 4 * mm
