from __future__ import annotations

import csv
import importlib.util
import io
import json
import os
import tempfile
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from .models import ArtifactCapabilities, ArtifactFormat, ArtifactRecord, ArtifactSpec, CapabilityStatus, TableBlock, TextBlock
from .renderers import ArtifactRenderError, ArtifactRendererUnavailable, render_artifact
from .store import ArtifactStore
from .validation import validate_artifact
from runtime_resources import ResourceAdmissionDenied

_RENDERER_MODULES: dict[ArtifactFormat, tuple[str, ...]] = {
    ArtifactFormat.PDF: ("reportlab", "pypdf", "barcode"),
    ArtifactFormat.DOCX: ("docx",),
    ArtifactFormat.XLSX: ("xlsxwriter",),
    ArtifactFormat.PPTX: ("pptx",),
    ArtifactFormat.YAML: ("yaml",),
    ArtifactFormat.PNG: ("PIL", "matplotlib"),
}


class ArtifactConversionError(ValueError):
    """Raised when the source cannot be converted without losing its meaning."""


def share_link_configured() -> bool:
    key = os.environ.get("AOI_ARTIFACT_SHARE_KEY", "")
    base = urlsplit(os.environ.get("AOI_PUBLIC_BASE_URL", ""))
    return bool(
        len(key) >= 16
        and base.scheme == "https"
        and base.netloc
        and not base.username
        and not base.password
        and not base.query
        and not base.fragment
    )


def _missing_renderer(file_format: ArtifactFormat) -> str | None:
    for module_name in _RENDERER_MODULES.get(file_format, ()):
        try:
            if importlib.util.find_spec(module_name) is None:
                return module_name
        except (ImportError, ValueError):
            return module_name
    return None


class ArtifactService:
    """Validates, renders, checks, and durably catalogs native artifacts."""

    def __init__(self, store: ArtifactStore) -> None:
        self.store = store
        self.resource_coordinator = None

    @contextmanager
    def _resource_admission(self, workload: str):
        coordinator = self.resource_coordinator
        if coordinator is None or coordinator.has_current_lease():
            yield
            return
        lease = coordinator.try_acquire(workload)
        if lease is None:
            decision = coordinator.last_decision
            raise ResourceAdmissionDenied(
                workload,
                str(decision.get("reason") or "resource_admission_denied"),
                cgroup_observed=bool(decision.get("cgroup_observed")),
            )
        with lease:
            yield

    def capabilities(self) -> ArtifactCapabilities:
        formats = {
            file_format: (
                CapabilityStatus.MISSING_DEPENDENCY
                if _missing_renderer(file_format)
                else CapabilityStatus.AVAILABLE
            )
            for file_format in ArtifactFormat
        }
        operations = {
            "create": CapabilityStatus.AVAILABLE,
            "revise": CapabilityStatus.AVAILABLE,
            "convert": CapabilityStatus.AVAILABLE,
            "download": CapabilityStatus.AVAILABLE,
            "preview": CapabilityStatus.AVAILABLE,
            "share_link": CapabilityStatus.AVAILABLE
            if share_link_configured()
            else CapabilityStatus.DISABLED,
        }
        return ArtifactCapabilities(formats=formats, operations=operations, max_artifact_bytes=self.store.max_artifact_bytes)

    def create(
        self,
        spec: ArtifactSpec,
        *,
        conversation_id: str,
        turn_id: str,
        parent_id: str | None = None,
        validation_metadata: dict[str, object] | None = None,
    ) -> ArtifactRecord:
        with self._resource_admission("artifact_render"):
            return self._create_admitted(
                spec,
                conversation_id=conversation_id,
                turn_id=turn_id,
                parent_id=parent_id,
                validation_metadata=validation_metadata,
            )

    def _create_admitted(
        self,
        spec: ArtifactSpec,
        *,
        conversation_id: str,
        turn_id: str,
        parent_id: str | None = None,
        validation_metadata: dict[str, object] | None = None,
    ) -> ArtifactRecord:
        missing = _missing_renderer(spec.format)
        if missing:
            raise ArtifactRendererUnavailable(
                f"{spec.format.value} output requires the optional dependency '{missing}'"
            )

        template_path = None
        if spec.template_artifact_id:
            template_path = self.store.resolve_path(spec.template_artifact_id)
            if template_path is None:
                raise ArtifactRenderError("template artifact is missing or unavailable")

        with tempfile.TemporaryDirectory(prefix="render-", dir=self.store.staging_root) as staging:
            staging_path = Path(staging)
            staging_path.chmod(0o700)
            rendered = render_artifact(spec, temp_dir=staging_path, template_path=template_path)
            validation = validate_artifact(rendered, spec)
            filename = spec.filename or f"{spec.title}.{spec.format.value}"
            return self.store.save_file(
                rendered.path,
                filename=filename,
                mime_type=rendered.mime_type,
                format=rendered.format,
                conversation_id=conversation_id,
                turn_id=turn_id,
                parent_id=parent_id,
                renderer=str(rendered.metadata.get("renderer", "unknown")),
                validation={
                    **validation,
                    **(validation_metadata or {}),
                    "renderer_metadata": rendered.metadata,
                },
            )

    def get(self, artifact_id: str) -> ArtifactRecord | None:
        return self.store.get(artifact_id)

    def revise(self, artifact_id: str, spec: ArtifactSpec, *, turn_id: str) -> ArtifactRecord:
        parent = self.store.get(artifact_id)
        if parent is None:
            raise KeyError("artifact not found")
        return self.create(
            spec,
            conversation_id=parent.conversation_id,
            turn_id=turn_id,
            parent_id=parent.id,
        )

    def convert(self, artifact_id: str, target_format: str, *, turn_id: str) -> ArtifactRecord:
        with self._resource_admission("artifact_convert"):
            return self._convert_admitted(artifact_id, target_format, turn_id=turn_id)

    def _convert_admitted(self, artifact_id: str, target_format: str, *, turn_id: str) -> ArtifactRecord:
        source = self.store.get(artifact_id)
        source_path = self.store.resolve_path(artifact_id)
        if source is None or source_path is None:
            raise KeyError("artifact not found")
        try:
            output_format = ArtifactFormat(target_format)
        except ValueError as exc:
            raise ArtifactConversionError("unsupported target format") from exc
        if output_format == source.format:
            raise ArtifactConversionError("source already uses the requested format")
        if output_format == ArtifactFormat.ZIP:
            raise ArtifactConversionError("conversion to ZIP requires explicit archive entries")
        text = _extract_text(source.format, source_path)
        if output_format in {ArtifactFormat.JSON, ArtifactFormat.YAML}:
            content = []
            data: dict[str, object] | None = {"text": text, "source_artifact_id": source.id}
        else:
            content = [TextBlock(type="paragraph", text=text or source.filename)]
            data = None
            if output_format == ArtifactFormat.CSV:
                rows = [[line] for line in (text.splitlines() or [source.filename])]
                content = [TableBlock(columns=["Text"], rows=rows)]
        spec = ArtifactSpec(
            format=output_format,
            title=Path(source.filename).stem,
            content=content,
            data=data,
        )
        return self.create(
            spec,
            conversation_id=source.conversation_id,
            turn_id=turn_id,
            parent_id=source.id,
            validation_metadata={
                "conversion_source_format": source.format.value,
                "conversion_method": "text_extraction",
                "conversion_warning": (
                    "This conversion extracts text. Charts, images, page layout, styling, and calculated formula results "
                    "are not preserved; review the output before sharing."
                ),
            },
        )


def _extract_text(file_format: ArtifactFormat, path: Path) -> str:
    if file_format in {ArtifactFormat.TXT, ArtifactFormat.MARKDOWN, ArtifactFormat.HTML, ArtifactFormat.SVG}:
        raw = path.read_text(encoding="utf-8")
        if file_format == ArtifactFormat.HTML:
            parser = _VisibleTextParser()
            parser.feed(raw)
            return "\n".join(parser.parts)
        if file_format == ArtifactFormat.SVG:
            from xml.etree import ElementTree

            return "\n".join(text for text in ElementTree.parse(path).getroot().itertext() if text.strip())
        return raw
    if file_format == ArtifactFormat.CSV:
        with path.open(encoding="utf-8", newline="") as file_handle:
            return "\n".join(" | ".join(row) for row in csv.reader(file_handle))
    if file_format == ArtifactFormat.JSON:
        return json.dumps(json.loads(path.read_text(encoding="utf-8")), ensure_ascii=False, indent=2)
    if file_format == ArtifactFormat.YAML:
        import yaml

        return json.dumps(yaml.safe_load(path.read_text(encoding="utf-8")), ensure_ascii=False, indent=2)
    if file_format == ArtifactFormat.PDF:
        from pypdf import PdfReader

        return "\n\n".join(page.extract_text() or "" for page in PdfReader(path).pages).strip()
    if file_format == ArtifactFormat.DOCX:
        from docx import Document

        document = Document(path)
        parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text]
        for table in document.tables:
            parts.extend(" | ".join(cell.text for cell in row.cells) for row in table.rows)
        return "\n".join(parts)
    if file_format == ArtifactFormat.XLSX:
        from openpyxl import load_workbook

        # Preserve formulas as text; cached results are deliberately unverified and may be #N/A.
        workbook = load_workbook(io.BytesIO(path.read_bytes()), read_only=True, data_only=False, keep_links=False)
        try:
            return "\n".join(
                " | ".join("" if value is None else str(value) for value in row)
                for sheet in workbook.worksheets
                for row in sheet.iter_rows(values_only=True)
                if any(value is not None for value in row)
            )
        finally:
            workbook.close()
    if file_format == ArtifactFormat.PPTX:
        from pptx import Presentation

        presentation = Presentation(path)
        return "\n".join(
            shape.text
            for slide in presentation.slides
            for shape in slide.shapes
            if shape.has_text_frame and shape.text
        )
    raise ArtifactConversionError(f"conversion from {file_format.value} is not supported")


class _VisibleTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        value = data.strip()
        if value:
            self.parts.append(value)
