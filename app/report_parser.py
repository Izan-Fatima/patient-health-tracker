"""Pure-Python PDF text extractor and lab-result line parser (plus image validation)."""

from __future__ import annotations

import io
import re
import zlib
from datetime import date, datetime
from typing import Any

from PIL import Image

from app.analysis import STANDARD_TESTS, StandardTestSpec

_DATE_PATTERNS = (
    (re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"), "%Y-%m-%d"),
    (re.compile(r"\b(\d{2}/\d{2}/\d{4})\b"), "%m/%d/%Y"),
    (re.compile(r"\b(\d{4}/\d{2}/\d{2})\b"), "%Y/%m/%d"),
    (re.compile(r"\b([A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})\b"), "%B %d, %Y"),
    (re.compile(r"\b([A-Za-z]{3}\s+\d{1,2},\s+\d{4})\b"), "%b %d, %Y"),
)

# Build alias list ordered longest-first so "Fasting Glucose" matches before "Glucose"
_ALIAS_TUPLES: list[tuple[str, StandardTestSpec]] = []
for _spec in STANDARD_TESTS:
    _ALIAS_TUPLES.append((_spec.name.lower(), _spec))
    for _alias in _spec.aliases:
        _ALIAS_TUPLES.append((_alias.lower(), _spec))
_ALIAS_TUPLES.sort(key=lambda item: len(item[0]), reverse=True)


def _unescape_pdf_literal(raw: bytes) -> str:
    text = raw.decode("latin-1", errors="ignore")
    out: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt in ("(", ")", "\\"):
                out.append(nxt)
                i += 2
                continue
            if nxt == "n":
                out.append("\n")
                i += 2
                continue
            if nxt == "r":
                out.append("\r")
                i += 2
                continue
            if nxt == "t":
                out.append("\t")
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_tj_strings(stream_bytes: bytes) -> list[str]:
    chunks: list[str] = []
    # Match (...) Tj or (...) ' or [...] TJ
    tj_array_re = re.compile(rb"\[(.*?)\]\s*TJ", re.DOTALL)
    paren_re = re.compile(rb"\(((?:\\.|[^\\()])*)\)")
    single_tj_re = re.compile(rb"\(((?:\\.|[^\\()])*)\)\s*(?:Tj|'|\" )")

    # Line-by-line within BT..ET blocks preserves reading order better
    bt_et_re = re.compile(rb"BT(.*?)ET", re.DOTALL)
    blocks = bt_et_re.findall(stream_bytes) or [stream_bytes]

    for block in blocks:
        # Process text-positioning operators sequentially
        token_re = re.compile(
            rb"\[(.*?)\]\s*TJ|\(((?:\\.|[^\\()])*)\)\s*(?:Tj|'|\" )",
            re.DOTALL,
        )
        block_parts: list[str] = []
        for match in token_re.finditer(block):
            if match.group(1) is not None:
                arr_parts = [
                    _unescape_pdf_literal(m.group(1))
                    for m in paren_re.finditer(match.group(1))
                ]
                if arr_parts:
                    block_parts.append("".join(arr_parts))
            elif match.group(2) is not None:
                block_parts.append(_unescape_pdf_literal(match.group(2)))
        if block_parts:
            chunks.append("\n".join(block_parts))
        else:
            # Fallback for array/single without newline hints
            for arr in tj_array_re.findall(block):
                parts = [_unescape_pdf_literal(m.group(1)) for m in paren_re.finditer(arr)]
                if parts:
                    chunks.append("".join(parts))
            for lit in single_tj_re.findall(block):
                chunks.append(_unescape_pdf_literal(lit))
    return chunks


def extract_text_from_pdf(pdf_bytes: bytes) -> str:
    """Extract embedded text from uncompressed or FlateDecode PDF content streams."""
    if not pdf_bytes.startswith(b"%PDF"):
        raise ValueError("File does not appear to be a valid PDF.")

    extracted_segments: list[str] = []
    stream_re = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.DOTALL)

    for match in stream_re.finditer(pdf_bytes):
        raw_stream = match.group(1)
        candidates = [raw_stream]
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                candidates.insert(0, zlib.decompress(raw_stream, wbits))
                break
            except zlib.error:
                continue

        for candidate in candidates:
            if b"Tj" in candidate or b"TJ" in candidate:
                lines = _extract_tj_strings(candidate)
                if lines:
                    extracted_segments.extend(lines)
                    break

    return "\n".join(seg.strip() for seg in extracted_segments if seg.strip())


def detect_report_date(text: str) -> str:
    for pattern, fmt in _DATE_PATTERNS:
        m = pattern.search(text)
        if m:
            try:
                return datetime.strptime(m.group(1), fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
    return date.today().strftime("%Y-%m-%d")


def extract_lab_rows_from_text(text: str) -> list[dict[str, Any]]:
    """Parse extracted report text for recognized lab test names and numeric values."""
    if not text.strip():
        return []

    default_date = detect_report_date(text)
    rows: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, float, str]] = set()

    for raw_line in text.splitlines():
        line = " ".join(raw_line.strip().split())
        if not line:
            continue
        lower_line = line.lower()

        matched_spec: StandardTestSpec | None = None
        match_end = -1
        for alias, spec in _ALIAS_TUPLES:
            pat = re.compile(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])")
            m = pat.search(lower_line)
            if m:
                matched_spec = spec
                match_end = m.end()
                break

        if matched_spec is None:
            continue

        remainder = line[match_end:]
        num_match = re.search(r"[:=\-\s]+(-?\d+(?:\.\d+)?)\s*([A-Za-z/%0-9\.\^]+)?", remainder)
        if not num_match:
            continue

        try:
            val = float(num_match.group(1))
        except ValueError:
            continue

        line_date = detect_report_date(line) if any(p[0].search(line) for p in _DATE_PATTERNS) else default_date
        raw_unit = (num_match.group(2) or "").strip()
        # Avoid mistaking words like "mg" without "/dL" or date tokens; prefer standard unit if unit looks non-unit
        unit = matched_spec.unit
        if raw_unit and any(ch in raw_unit for ch in ("/", "%")) or raw_unit.lower() in {"mmhg", "miu/l", "mg/dl", "g/dl", "ng/ml"}:
            unit = raw_unit

        dedup_key = (matched_spec.name, val, line_date)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        rows.append(
            {
                "test_name": matched_spec.name,
                "value": val,
                "unit": unit,
                "ref_low": matched_spec.ref_low,
                "ref_high": matched_spec.ref_high,
                "better_direction": matched_spec.better_direction,
                "test_date": line_date,
                "notes": "Extracted from uploaded report",
            }
        )

    return rows


def inspect_uploaded_report(file_bytes: bytes, filename: str, content_type: str) -> dict[str, Any]:
    """Validate uploaded PDF or image and attempt lab-result extraction."""
    lower_name = filename.lower()
    is_pdf = lower_name.endswith(".pdf") or content_type == "application/pdf"

    if is_pdf:
        extracted_text = extract_text_from_pdf(file_bytes)
        rows = extract_lab_rows_from_text(extracted_text)
        if rows:
            message = f"Detected {len(rows)} lab result(s) from PDF text. Review and edit below before saving."
        elif extracted_text.strip():
            message = (
                "Text was read from the PDF, but no standard lab test rows matched automatically. "
                "Add the rows manually below using the document preview."
            )
        else:
            message = (
                "No embedded text layer was found in this PDF (it may be a scanned image PDF). "
                "Review the preview and enter the lab results below."
            )
        return {
            "kind": "pdf",
            "extracted_text": extracted_text,
            "rows": rows,
            "message": message,
        }

    # Image validation via Pillow
    try:
        with Image.open(io.BytesIO(file_bytes)) as img:
            img.verify()
        with Image.open(io.BytesIO(file_bytes)) as img:
            meta_parts = [str(v) for v in img.info.values() if isinstance(v, str)]
            meta_text = "\n".join(meta_parts)
    except Exception as exc:
        raise ValueError("Uploaded file is not a valid supported image (PNG, JPG, WEBP).") from exc

    rows = extract_lab_rows_from_text(meta_text)
    if rows:
        message = f"Detected {len(rows)} lab result(s) from image metadata. Review before saving."
    else:
        message = (
            "Image saved privately. Automatic OCR is not installed on this server; "
            "review the image preview and enter or verify the lab values below."
        )
    return {
        "kind": "image",
        "extracted_text": meta_text,
        "rows": rows,
        "message": message,
    }


def build_sample_lab_pdf_bytes() -> bytes:
    """Create a minimal, valid, single-page text PDF lab report for testing Page 5."""
    lines = [
        "PATIENT LAB REPORT - SUMMARY",
        "Collection Date: 2026-12-10",
        "Fasting Glucose: 94 mg/dL (Ref: 70 - 99)",
        "HbA1c: 6.6 % (Target: < 5.7)",
        "LDL Cholesterol: 136 mg/dL (Target: < 100)",
        "HDL Cholesterol: 48 mg/dL (Target: >= 40)",
        "Systolic Blood Pressure: 118 mmHg (Target: <= 120)",
    ]
    stream_lines = ["BT", "/F1 12 Tf", "50 750 Td", "18 TL"]
    for idx, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx == 0:
            stream_lines.append(f"({escaped}) Tj")
        else:
            stream_lines.append(f"T* ({escaped}) Tj")
    stream_lines.append("ET")
    stream_bytes = "\n".join(stream_lines).encode("latin-1")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
        ),
        (
            f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
    buf.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.write(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("latin-1")
    )
    return buf.getvalue()
