import io
import os
import secrets
from flask import current_app
from PIL import Image
from werkzeug.utils import secure_filename
from app.extensions import db
from app.models import UploadedFile


class UploadError(ValueError):
    pass


def save_image(file, kind, user=None, private=False, max_side=1600):
    """Validate (extension + real image decode), strip metadata, re-encode and store. Returns stored name."""
    if not file or not getattr(file, "filename", ""):
        raise UploadError("No file selected")
    name = secure_filename(file.filename)
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in current_app.config["ALLOWED_IMAGE_EXT"]:
        raise UploadError("Only PNG, JPG or WEBP images are allowed")
    data = file.read()
    if len(data) > current_app.config["MAX_CONTENT_LENGTH"]:
        raise UploadError("File too large")
    try:
        img = Image.open(io.BytesIO(data))
        img.verify()
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:
        raise UploadError("File is not a valid image")
    img = img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB")
    img.thumbnail((max_side, max_side))
    fname = f"{kind}-{secrets.token_hex(10)}.webp"
    root = current_app.config["UPLOAD_PRIVATE_DIR" if private else "UPLOAD_PUBLIC_DIR"]
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, fname)
    img.save(path, "WEBP", quality=85)
    db.session.add(UploadedFile(user_id=getattr(user, "id", None), kind=kind, path=fname,
                                original_name=name[:200], size=os.path.getsize(path), private=private))
    return fname if private else f"uploads/{fname}"
