"""Bounded pixel-only raster derivation; original bytes never form the result."""
import io
import warnings

import PIL
from PIL import Image, ImageOps, UnidentifiedImageError

from apps.upload_security.contract import MAX_BYTES
from tools.written_fatwa_preview.native_preflight import NATIVE_MAX_PIXELS


class RasterError(ValueError):
    pass


class _TooLarge(RasterError):
    pass


class _BoundedOutput(io.BytesIO):
    def write(self, value):
        if self.tell() + len(value) > MAX_BYTES:
            raise _TooLarge("image_projection_size")
        return super().write(value)


def _encode(image, compression):
    with _BoundedOutput() as output:
        image.save(output, format="PNG", compress_level=compression)
        return output.getvalue()


def _size_valid(width, height):
    return (
        type(width) is int and type(height) is int
        and 1 <= width <= 8192 and 1 <= height <= 8192
        and width * height <= NATIVE_MAX_PIXELS
    )


def project_raster(raw, media_type, width, height):
    """Decode exact verified dimensions, orient pixels and strip all metadata.

    PNG is regenerated from pixel-only data; if necessary, reduce dimensions
    deterministically to keep the derivative within the existing byte budget.
    Original dimensions are checked before EXIF orientation is applied.
    """
    formats = {"image/png": "PNG", "image/jpeg": "JPEG"}
    if (PIL.__version__ != "13.0.0" or type(raw) is not bytes or not 1 <= len(raw) <= MAX_BYTES
            or type(media_type) is not str or media_type not in formats or not _size_valid(width, height)):
        raise RasterError("image_projection_invalid")
    expected = formats[media_type]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw), formats=[expected]) as image:
                if (image.format != expected or image.size != (width, height)
                        or getattr(image, "n_frames", 1) != 1):
                    raise RasterError("image_projection_format")
                image.verify()
            with Image.open(io.BytesIO(raw), formats=[expected]) as image:
                image.load()
                orientation = image.getexif().get(274, 1)
                if type(orientation) is not int or not 1 <= orientation <= 8:
                    raise RasterError("image_projection_orientation")
                oriented = ImageOps.exif_transpose(image)
                if not _size_valid(*oriented.size):
                    raise RasterError("image_projection_dimensions")
                mode = "RGBA" if ("A" in oriented.getbands() or "transparency" in oriented.info) else "RGB"
                converted = oriented.convert(mode)
                # Do not retain EXIF, ICC, untrusted text/chunks, comments,
                # filenames, palettes or other source-image info dictionaries.
                clean = Image.frombytes(mode, converted.size, converted.tobytes())
            for _ in range(16):
                for compression in (6, 1, 9, 0):
                    try:
                        result = _encode(clean, compression)
                    except _TooLarge:
                        # Smaller dimensions are next if all candidates exceed
                        # the budget. No unbounded output is returned.
                        continue
                    if result != raw and result.startswith(b"\x89PNG\r\n\x1a\n"):
                        return result, clean.width, clean.height
                next_size = (max(1, clean.width*3//4), max(1, clean.height*3//4))
                if next_size == clean.size:
                    break
                clean = clean.resize(next_size, resample=Image.Resampling.LANCZOS)
    except RasterError:
        raise
    except (OSError, ValueError, TypeError, SyntaxError, OverflowError, Image.DecompressionBombWarning,
            Image.DecompressionBombError, UnidentifiedImageError) as exc:
        raise RasterError("image_projection_decode") from exc
    raise RasterError("image_projection_size")
