from __future__ import annotations

import base64
import io
import sys
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from demo_app.materials import parse_material_upload  # noqa: E402


class MaterialParsingTests(unittest.TestCase):
    def test_parse_txt_upload(self) -> None:
        encoded = base64.b64encode("hello 资料".encode("utf-8")).decode("ascii")

        parsed = parse_material_upload("notes.txt", encoded)

        self.assertEqual(parsed["filename"], "notes.txt")
        self.assertIn("hello 资料", parsed["text"])

    def test_parse_markdown_upload(self) -> None:
        encoded = base64.b64encode("# Title\n\n- point".encode("utf-8")).decode("ascii")

        parsed = parse_material_upload("brief.md", encoded)

        self.assertEqual(parsed["kind"], "md")
        self.assertIn("# Title", parsed["text"])

    def test_parse_docx_upload(self) -> None:
        xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Word 资料内容</w:t></w:r></w:p></w:body></w:document>"
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", xml)
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")

        parsed = parse_material_upload("brief.docx", encoded)

        self.assertEqual(parsed["kind"], "docx")
        self.assertIn("Word 资料内容", parsed["text"])


if __name__ == "__main__":
    unittest.main()
