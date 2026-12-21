"""Turn files the client drops into the chat into content blocks Claude can read."""

import base64
import binascii

from pydantic import BaseModel

MAX_BYTES = 20 * 1024 * 1024
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
TEXT_SUFFIXES = (".csv", ".txt", ".json", ".tsv")


class Upload(BaseModel):
    name: str
    type: str = ""
    data: str  # base64


class UploadError(ValueError):
    pass


def to_attachment(u: Upload) -> dict:
    """Check an upload and return a provider-neutral attachment: {kind, name, media_type, data}.

    kind is pdf or image (data stays base64) or text (data is the decoded text).
    """
    try:
        raw = base64.b64decode(u.data, validate=True)
    except binascii.Error as e:
        raise UploadError(f"{u.name}: not valid base64") from e
    if len(raw) > MAX_BYTES:
        raise UploadError(f"{u.name} is larger than 20 MB")
    name = u.name.lower()
    if u.type == "application/pdf" or name.endswith(".pdf"):
        if raw[:5] != b"%PDF-":
            raise UploadError(f"{u.name} doesn't look like a PDF")
        if b"/Encrypt" in raw[:200_000] or b"/Encrypt" in raw[-200_000:]:
            raise UploadError(
                f"{u.name} is password protected. Open it, print or save it as a new PDF without a "
                "password, and send that instead."
            )
        return {"kind": "pdf", "name": u.name, "media_type": "application/pdf", "data": u.data}
    if u.type in IMAGE_TYPES:
        return {"kind": "image", "name": u.name, "media_type": u.type, "data": u.data}
    if u.type.startswith("text/") or name.endswith(TEXT_SUFFIXES):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise UploadError(f"{u.name} isn't readable text") from e
        return {"kind": "text", "name": u.name, "media_type": "text/plain", "data": text}
    raise UploadError(f"I can read PDFs, photos (PNG/JPEG) and CSV or text files. {u.name} is none of those.")
