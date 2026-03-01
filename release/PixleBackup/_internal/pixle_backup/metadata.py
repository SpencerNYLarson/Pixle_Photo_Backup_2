from pathlib import Path
from typing import Dict, Any

try:
    from PIL import Image, ExifTags  # type: ignore
except Exception:
    Image = None
    ExifTags = None


def extract_metadata(path: str | Path) -> Dict[str, Any]:
    p = Path(path)
    ext = p.suffix.lower()
    data: Dict[str, Any] = {"ext": ext, "media_type": "image" if ext in {".jpg", ".jpeg", ".png", ".heic", ".webp", ".tif", ".tiff"} else "video"}

    if Image and data["media_type"] == "image":
        try:
            with Image.open(p) as img:
                exif_raw = img._getexif() or {}
                # Map Exif tag names
                tagmap = {ExifTags.TAGS.get(k, str(k)): v for k, v in exif_raw.items()} if ExifTags else {}
                data.update({
                    "EXIF:DateTimeOriginal": tagmap.get("DateTimeOriginal"),
                    "EXIF:SubSecTimeOriginal": tagmap.get("SubSecTimeOriginal"),
                    "EXIF:Make": tagmap.get("Make"),
                    "EXIF:Model": tagmap.get("Model"),
                    "EXIF:Orientation": tagmap.get("Orientation"),
                    "EXIF:ImageWidth": img.size[0],
                    "EXIF:ImageLength": img.size[1],
                })
        except Exception:
            pass

    # Video metadata placeholder (ffprobe/MediaInfo could be added later)
    return data


def build_secondary_key(meta: Dict[str, Any]) -> str | None:
    """Build a stable secondary dedup key for images. Returns None if not applicable."""
    if meta.get("media_type") != "image":
        return None
    fields = [
        str(meta.get("EXIF:DateTimeOriginal") or ""),
        str(meta.get("EXIF:SubSecTimeOriginal") or ""),
        str(meta.get("EXIF:Make") or ""),
        str(meta.get("EXIF:Model") or ""),
        str(meta.get("EXIF:Orientation") or ""),
        str(meta.get("EXIF:ImageWidth") or ""),
        str(meta.get("EXIF:ImageLength") or ""),
        str(meta.get("ext") or ""),
    ]
    key = "|".join(fields)
    # If all fields are empty, don't use a secondary key
    return key if any(f for f in fields) else None
