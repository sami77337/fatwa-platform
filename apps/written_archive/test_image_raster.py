"""Pure synthetic pixels; no Django, database, private image, or source rights."""
import io
import random
import unittest

from PIL import Image, PngImagePlugin

from apps.written_archive.image_raster import RasterError, project_raster
from apps.upload_security.contract import MAX_BYTES


class RasterProjectionTests(unittest.TestCase):
    def test_png_metadata_and_trailing_payload_stripped_pixel_exact(self):
        im = Image.new("RGBA", (7, 4), (1, 2, 3, 127))
        info = PngImagePlugin.PngInfo()
        info.add_text("private", "fixture_secret")
        buffer = io.BytesIO()
        im.save(buffer, format="PNG", pnginfo=info)
        source = buffer.getvalue() + b"fixture_trailing_content"
        result, width, height = project_raster(source, "image/png", 7, 4)
        self.assertNotEqual(result, source)
        self.assertNotIn(b"fixture_secret", result)
        self.assertNotIn(b"fixture_trailing_content", result)
        self.assertEqual((width, height), (7, 4))
        with Image.open(io.BytesIO(result)) as projected:
            self.assertEqual(projected.format, "PNG")
            self.assertEqual(projected.info, {})
            self.assertEqual(projected.tobytes(), im.tobytes())

    def test_jpeg_is_pixel_only_png_bounded_even_when_source_compressed(self):
        pixels = random.Random(19).randbytes(600*600*3)
        im = Image.frombytes("RGB", (600, 600), pixels)
        source = io.BytesIO()
        im.save(source, format="JPEG", quality=15, comment=b"fixture_jpeg_secret")
        self.assertLessEqual(len(source.getvalue()), MAX_BYTES)
        result, width, height = project_raster(source.getvalue(), "image/jpeg", 600, 600)
        self.assertLessEqual(len(result), MAX_BYTES)
        self.assertLess(width, 600)
        self.assertLess(height, 600)
        with Image.open(io.BytesIO(result)) as projected:
            self.assertEqual(projected.format, "PNG")
            self.assertEqual(projected.info, {})
            self.assertEqual(projected.size, (width, height))
        self.assertNotIn(b"fixture_jpeg_secret", result)

    def test_reject_wrong_format_dimensions_non_raster_animated_large(self):
        buffer = io.BytesIO()
        Image.new("RGB", (2, 2)).save(buffer, format="PNG")
        valid = buffer.getvalue()
        animated = io.BytesIO()
        Image.new("RGB", (2, 2), "red").save(
            animated, format="PNG", save_all=True, append_images=[Image.new("RGB", (2, 2), "blue")])
        large = io.BytesIO()
        Image.new("RGB", (2001, 2000)).save(large, format="PNG")
        for raw, media, w, h in (
            (valid, "image/png", 2, 3), (valid, "image/jpeg", 2, 2),
            (b"<svg/>", "image/png", 2, 2),
            (animated.getvalue(), "image/png", 2, 2),
            (large.getvalue(), "image/png", 2001, 2000),
            (valid + b"x"*MAX_BYTES, "image/png", 2, 2),
        ):
            with self.subTest(media=media, width=w, height=h), self.assertRaises(RasterError):
                project_raster(raw, media, w, h)

    def test_exif_orientation_applied_without_retaining_exif(self):
        buffer = io.BytesIO()
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (5, 3), "red").save(buffer, format="JPEG", exif=exif)
        result, width, height = project_raster(buffer.getvalue(), "image/jpeg", 5, 3)
        self.assertEqual((width, height), (3, 5))
        with Image.open(io.BytesIO(result)) as projected:
            self.assertEqual(projected.getexif(), {})
            self.assertEqual(projected.info, {})

    def test_source_equal_encoding_still_produces_distinct_derivative(self):
        source = io.BytesIO()
        Image.new("RGB", (1, 1), "red").save(source, format="PNG", compress_level=6)
        result, width, height = project_raster(source.getvalue(), "image/png", 1, 1)
        self.assertNotEqual(result, source.getvalue())
        self.assertEqual((width, height), (1, 1))
