"""Private request intake. Original files are processed in memory or temporary storage."""
from pathlib import Path
import os
import subprocess
import tempfile

import httpx
from fastapi import HTTPException

MAX_BYTES = 15 * 1024 * 1024


def extract_pdf(raw: bytes) -> tuple[str, str]:
    try:
        import pymupdf
    except ImportError as exc:
        raise HTTPException(503, "PDF extraction dependency is unavailable") from exc
    try:
        document = pymupdf.open(stream=raw, filetype="pdf")
    except Exception as exc:
        raise HTTPException(400, "Invalid PDF") from exc
    with document:
        if document.is_encrypted or document.page_count > 30:
            raise HTTPException(400, "Upload an unencrypted PDF of at most 30 pages")
        parts = []
        used_ocr = False
        for page in document:
            content = page.get_text().strip()
            if not content:
                used_ocr = True
                tessdata = os.getenv("TESSDATA_PREFIX") or str(Path(__file__).resolve().parents[2] / "tessdata")
                if Path(tessdata).exists():
                    try:
                        content = page.get_text(textpage=page.get_textpage_ocr(language=os.getenv("OCR_LANGUAGE", "eng"), dpi=150, full=True, tessdata=tessdata)).strip()
                    except RuntimeError as exc:
                        raise HTTPException(503, "OCR language data is unavailable") from exc
                    parts.append(content)
                    continue
                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "page.png"
                    page.get_pixmap(dpi=150).save(path)
                    try:
                        result = subprocess.run([os.getenv("TESSERACT_BIN", "tesseract"), str(path), "stdout", "-l", os.getenv("OCR_LANGUAGE", "eng")],
                                                capture_output=True, check=True, timeout=30)
                        content = result.stdout.decode("utf-8", errors="replace").strip()
                    except (OSError, subprocess.SubprocessError) as exc:
                        raise HTTPException(503, "Scanned PDF requires configured Tesseract OCR") from exc
            parts.append(content)
    return "\n".join(parts).strip(), "pdf_ocr" if used_ocr else "pdf_text"


def transcribe(raw: bytes, filename: str, content_type: str) -> tuple[str, str]:
    key = os.getenv("AI_API_KEY", "").strip()
    model = os.getenv("TRANSCRIPTION_MODEL", "").strip()
    if not key or not model:
        raise HTTPException(503, "Voice transcription is not configured. Enter your request as text.")
    base = os.getenv("AI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    try:
        response = httpx.post(f"{base}/audio/transcriptions", headers={"Authorization": f"Bearer {key}"},
                              data={"model": model}, files={"file": (Path(filename).name, raw, content_type)}, timeout=90)
        response.raise_for_status()
        return str(response.json()["text"]).strip(), "voice"
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(503, "Voice transcription unavailable. Retry or enter text.") from exc


def extract_upload(raw: bytes, filename: str, content_type: str) -> dict:
    if not raw or len(raw) > MAX_BYTES:
        raise HTTPException(400, "Upload a nonempty file no larger than 15 MB")
    if raw.startswith(b"%PDF-"):
        text, method = extract_pdf(raw)
    elif content_type.startswith("audio/") or Path(filename).suffix.lower() in {".mp3", ".wav", ".m4a", ".ogg", ".webm", ".aac"}:
        text, method = transcribe(raw, filename, content_type)
    else:
        raise HTTPException(400, "Choose PDF or audio")
    if not text:
        raise HTTPException(422, "No text extracted. Try a clearer recording or document.")
    if len(text) > 12000:
        raise HTTPException(422, "Extracted request exceeds 12,000 characters; upload a shorter request")
    return {"text": text, "method": method, "requires_review": True}
