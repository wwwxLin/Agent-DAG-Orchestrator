"""File parsing helpers for user-supplied reference materials."""

from __future__ import annotations

import base64
import io
import re
import zipfile
from pathlib import Path
from typing import Dict
from xml.etree import ElementTree

from agent_dag_orchestrator.references import normalize_reference_materials

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_PARSED_CHARS = 16000


class MaterialParseError(ValueError):
    pass


def parse_material_upload(filename: str, content_base64: str) -> Dict[str, str]:
    name = Path(filename or "material.txt").name
    suffix = Path(name).suffix.lower()
    try:
        raw = base64.b64decode(content_base64, validate=True)
    except Exception as exc:
        raise MaterialParseError("Invalid base64 file content.") from exc

    if not raw:
        raise MaterialParseError("Uploaded file is empty.")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise MaterialParseError("File is too large. Max size is 8 MB.")

    if suffix in {".txt", ".md", ".markdown"}:
        text = _decode_text(raw)
    elif suffix == ".docx":
        text = _extract_docx_text(raw)
    elif suffix == ".pdf":
        text = _extract_pdf_text(raw)
    else:
        raise MaterialParseError("Unsupported file type. Please upload PDF, DOCX, MD, or TXT.")

    text = _clean_text(text)
    if not text:
        raise MaterialParseError("No readable text was extracted from this file.")

    normalized = normalize_reference_materials(
        ["File: %s\n\n%s" % (name, text)],
        max_total_chars=MAX_PARSED_CHARS,
    )
    return {
        "filename": name,
        "kind": suffix.lstrip(".") or "text",
        "text": normalized[0] if normalized else "",
    }


def _decode_text(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_docx_text(raw: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            xml_bytes = archive.read("word/document.xml")
    except Exception as exc:
        raise MaterialParseError("Could not read DOCX text.") from exc

    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError as exc:
        raise MaterialParseError("Could not parse DOCX document XML.") from exc

    chunks = []
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag == "t" and element.text:
            chunks.append(element.text)
        elif tag == "tab":
            chunks.append("\t")
        elif tag in {"br", "p"}:
            chunks.append("\n")
    return "".join(chunks)


def _extract_pdf_text(raw: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise MaterialParseError("PDF parsing requires pypdf. Install demo dependencies with pip install -e '.[demo]'.") from exc

    try:
        reader = PdfReader(io.BytesIO(raw))
    except Exception as exc:
        raise MaterialParseError("Could not read PDF file.") from exc

    pages = []
    for index, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        if text.strip():
            pages.append("[Page %d]\n%s" % (index, text.strip()))
    return "\n\n".join(pages)


def _clean_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return text.strip()
