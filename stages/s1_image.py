"""Stage 1 image intake (ADR-047): PNG / JPEG / TIFF / BMP resumes -> a clean PDF.

Real-life resumes often arrive as a phone photo or a scan. The pipeline is PDF
based, so an accepted image is converted here, at intake:

  * decoded with Pillow under a pixel budget (``max_pixels``; Pillow's own
    decompression-bomb guard is set to the same bound), multi-frame TIFF up to
    ``max_pages`` frames;
  * EXIF orientation applied (phone photos are stored sideways);
  * pixels RE-ENCODED into a new PDF (one page per frame): EXIF / XMP / ICC
    metadata, comments and any data appended after the image (polyglots) never
    reach later stages - content disarm by construction;
  * page size from the image's DPI when it is plausible (100-600), otherwise
    the width is fitted to A4 (8.27 in), so OCR sees a normal text scale.

The upload's sha256 stays the ORIGINAL image's (versioning / audit identity).
"""
from __future__ import annotations

import io
from dataclasses import dataclass

IMAGE_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpeg"),
    (b"II*\x00", "tiff"),
    (b"MM\x00*", "tiff"),
    (b"BM", "bmp"),
)
IMAGE_EXTENSIONS = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".tif": "tiff", ".tiff": "tiff", ".bmp": "bmp"}
A4_WIDTH_IN = 8.27
MIN_SIDE_PX = 300          # smaller than this cannot hold a readable resume


class ImageIntakeError(Exception):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


@dataclass
class ImageConversion:
    pdf_bytes: bytes
    frames: int
    width_px: int
    height_px: int
    dpi: float


def sniff_image(data: bytes):
    for magic, kind in IMAGE_MAGIC:
        if data.startswith(magic):
            return kind
    return None


def _dpi(img, width_px: int) -> float:
    try:
        d = img.info.get("dpi")
        if d and 100 <= float(d[0]) <= 600:
            return float(d[0])
    except Exception:
        pass
    return max(72.0, width_px / A4_WIDTH_IN)


def image_to_pdf(data: bytes, max_pixels: int, max_pages: int) -> ImageConversion:
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = int(max_pixels)
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data))
            img.size  # header only
    except Image.DecompressionBombError as e:
        raise ImageIntakeError("image_exceeds_max_pixels", str(e)[:120])
    except Exception as e:
        raise ImageIntakeError("corrupt_image", type(e).__name__)
    if img.width * img.height > max_pixels:
        raise ImageIntakeError("image_exceeds_max_pixels", f"{img.width}x{img.height}")
    frames = int(getattr(img, "n_frames", 1) or 1)
    if frames > max_pages:
        raise ImageIntakeError("too_many_pages", f"{frames} frames")

    import pymupdf
    out = pymupdf.open()
    first = None
    for i in range(frames):
        try:
            img.seek(i)
            frame = ImageOps.exif_transpose(img) if i == 0 else img.copy()
            frame.load()
        except Exception as e:
            raise ImageIntakeError("corrupt_image", type(e).__name__)
        if frame.width * frame.height > max_pixels:
            raise ImageIntakeError("image_exceeds_max_pixels", f"{frame.width}x{frame.height}")
        if min(frame.width, frame.height) < MIN_SIDE_PX:
            raise ImageIntakeError("image_too_small", f"{frame.width}x{frame.height}")
        rgb = frame.convert("L") if frame.mode in ("1", "L", "LA") else frame.convert("RGB")
        dpi = _dpi(img, rgb.width)
        buf = io.BytesIO()
        # lossless for line art / small images, high-quality JPEG for photos
        if rgb.mode == "L" or rgb.width * rgb.height <= 2_500_000:
            rgb.save(buf, format="PNG", optimize=False)
        else:
            rgb.save(buf, format="JPEG", quality=92, subsampling=0)
        w_pt, h_pt = rgb.width * 72.0 / dpi, rgb.height * 72.0 / dpi
        page = out.new_page(width=w_pt, height=h_pt)
        page.insert_image(page.rect, stream=buf.getvalue())
        if first is None:
            first = (rgb.width, rgb.height, dpi)
    out.set_metadata({})
    pdf = out.tobytes(garbage=3, deflate=True)
    out.close()
    return ImageConversion(pdf_bytes=pdf, frames=frames, width_px=first[0], height_px=first[1], dpi=first[2])
