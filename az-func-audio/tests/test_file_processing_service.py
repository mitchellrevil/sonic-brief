import io
from unittest.mock import Mock

import pytest


@pytest.mark.unit
class TestFileProcessingServicePdfExtraction:
    def test_extracts_text_in_page_order_and_skips_blank_pages(self, file_processing_service):
        from reportlab.pdfgen.canvas import Canvas

        buffer = io.BytesIO()
        document = Canvas(buffer)
        document.drawString(72, 720, "First page")
        document.showPage()
        document.showPage()
        document.drawString(72, 720, "Last page")
        document.save()

        result = file_processing_service._extract_pdf_text(buffer.getvalue())

        assert result.strip() == "First page\n\n\nLast page"

    def test_rejects_malformed_pdf(self, file_processing_service):
        from pypdf.errors import PdfReadError

        with pytest.raises(PdfReadError):
            file_processing_service._extract_pdf_text(b"not a PDF")


@pytest.mark.unit
class TestFileProcessingServiceDocxExtraction:
    def test_extract_docx_text_with_python_docx(self, file_processing_service):
        # Build an in-memory docx with python-docx
        try:
            from docx import Document
        except ImportError:
            pytest.skip("python-docx not available")

        doc = Document()
        doc.add_paragraph("Hello world")
        doc.add_paragraph("Second paragraph")
        buf = io.BytesIO()
        doc.save(buf)
        doc_bytes = buf.getvalue()

        result = file_processing_service._extract_docx_text(doc_bytes)
        assert "Hello world" in result
        assert "Second paragraph" in result

    def test_extract_docx_text_fallback_to_docx2txt_when_python_docx_fails(self, monkeypatch, file_processing_service):
        # Simulate python-docx failing and docx2txt returning expected text
        def fake_document(_):
            raise RuntimeError("simulated python-docx failure")

        monkeypatch.setattr('transcripts.documents.Document', fake_document)
        monkeypatch.setattr('transcripts.documents.docx2txt', Mock(process=Mock(return_value="fallback text")))

        # Any bytes will do since we're mocking the processing
        result = file_processing_service._extract_docx_text(b"fake-docx-bytes")
        assert result == "fallback text"

    def test_recovers_word_text_despite_missing_package_metadata(self, file_processing_service):
        from docx import Document
        from zipfile import ZipFile

        original = io.BytesIO()
        document = Document()
        document.add_paragraph("Readable text despite missing metadata")
        document.save(original)

        reduced_package = io.BytesIO()
        with ZipFile(original) as source, ZipFile(reduced_package, "w") as reduced:
            for name in source.namelist():
                if name != "[Content_Types].xml":
                    reduced.writestr(name, source.read(name))

        assert file_processing_service._extract_docx_text(reduced_package.getvalue()) == (
            "Readable text despite missing metadata"
        )

    def test_rejects_a_corrupt_word_package_with_a_specific_failure(self, file_processing_service):
        from core.failure_reason import explain_failure
        from transcripts.documents import FileProcessingError

        with pytest.raises(FileProcessingError) as error:
            file_processing_service._extract_docx_text(b"not an OOXML package")

        assert explain_failure(error.value)["code"] == "invalid_source"


@pytest.mark.unit
class TestFileProcessingServiceVttExtraction:
    def test_teams_export_skips_cue_ids_and_decodes_speakers(self, file_processing_service):
        content = """WEBVTT

meeting-id/5-0
00:00:04.351 --> 00:00:05.431
<v Alex (RESEARCH &amp; SUPPORT)>First line
continues here.</v>

meeting-id/6-0
00:00:06.871 --> 00:00:07.671
<v Jordan>Second line.</v>
"""

        result = file_processing_service._process_vtt_content(content)

        assert "--- Alex (RESEARCH & SUPPORT) ---" in result
        assert "First line\n  continues here." in result
        assert "--- Jordan ---" in result
        assert "Second line." in result
        assert "meeting-id" not in result
        assert "WEBVTT" not in result
        assert "-->" not in result

    def test_preserves_speakers_and_all_concatenated_segments(self, file_processing_service):
        content = """WEBVTT

00:00:00.000 --> 00:00:01.000
<v Alice>Hello from the first segment.</v>

WEBVTT

00:00:00.000 --> 00:00:01.000
<v Bob>Hello from the second segment.</v>
"""

        result = file_processing_service._process_vtt_content(content)

        assert "--- Alice ---" in result
        assert "Hello from the first segment." in result
        assert "--- Bob ---" in result
        assert "Hello from the second segment." in result

    def test_preserves_named_voice_annotations_with_classes(self, file_processing_service):
        content = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v.meeting.speaker Alex>Hello</v>"
        result = file_processing_service._process_vtt_content(content)
        assert "--- Alex ---" in result
        assert "Hello" in result
        assert "<v" not in result
