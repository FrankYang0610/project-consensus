"""Upload privacy tests using synthetic camera data only."""
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from PIL import ExifTags, Image, ImageOps, ImageSequence, PngImagePlugin

from .serializers import ImageUploadSerializer


def snapshot(data):
    with Image.open(BytesIO(data)) as image:
        frames = [
            (ImageOps.exif_transpose(frame).convert("RGBA").tobytes(), frame.info.get("duration"))
            for frame in ImageSequence.Iterator(image)
        ]
        return frames, image.info.get("loop"), image.info.get("icc_profile")


class UploadPrivacyTests(SimpleTestCase):
    def serialize(self, data, fmt):
        file = SimpleUploadedFile(f"photo.{fmt.lower()}", data)
        serializer = ImageUploadSerializer(data={"folder": "images", "image": file})
        serializer.is_valid(raise_exception=True)
        upload = serializer.validated_data["image"]
        self.assertEqual(upload.content_type, Image.MIME[fmt])
        return upload.read()

    def test_strips_camera_location_and_text_without_rotating_or_recompressing(self):
        photo = Image.new("RGB", (160, 96), "blue")
        photo.paste("red", (0, 0, 80, 40))
        tags = Image.Exif()
        tags[ExifTags.Base.Model] = "Example camera"
        tags[ExifTags.Base.Orientation] = 6
        tags[ExifTags.Base.GPSInfo] = {1: "N", 2: (0, 1, 0), 3: "E", 4: (0, 1, 0)}
        text = PngImagePlugin.PngInfo()
        text.add_text("Creator", "Example artist", zip=True)
        text.add_itxt("XML:com.adobe.xmp", "Example location")
        for fmt, options in [
            ("JPEG", {"progressive": True, "comment": b"Example artist", "xmp": b"Example location"}),
            ("PNG", {"pnginfo": text}),
            ("WEBP", {"xmp": b"Example location"}),
        ]:
            with self.subTest(fmt=fmt):
                buffer = BytesIO()
                photo.save(buffer, fmt, exif=tags.tobytes(), icc_profile=b"test-profile", **options)
                original = buffer.getvalue()
                clean = self.serialize(original, fmt)
                self.assertEqual(snapshot(clean), snapshot(original))
                self.assertNotIn(b"Example", clean)
                with Image.open(BytesIO(clean)) as image:
                    self.assertEqual(dict(image.getexif()), {ExifTags.Base.Orientation: 6})
                    self.assertNotIn("xmp", image.info)
                    self.assertNotIn("Creator", image.info)
                self.assertEqual(self.serialize(clean, fmt), clean)

    def test_motion_photo_keeps_only_the_primary_jpeg(self):
        photo = Image.new("RGB", (160, 96), "navy")
        for options in ({}, {"progressive": True, "xmp": b"Motion Photo"}):
            buffer = BytesIO()
            # A marker inside a length-delimited profile is not the end of the image.
            photo.save(buffer, "JPEG", icc_profile=b"profile\xff\xd9data", **options)
            still = buffer.getvalue()
            clean = self.serialize(still, "JPEG")
            self.assertEqual(snapshot(clean), snapshot(still))
            for trailer in (b"ftypmp42video", b"ftypmp42\xff\xe1\x00\x00video"):
                with self.subTest(options=options, trailer=trailer):
                    self.assertEqual(self.serialize(still + trailer, "JPEG"), clean)

    def test_animated_uploads_keep_frames_timing_transparency_and_loop(self):
        frames = [Image.new("RGBA", (128, 128), colour) for colour in ("red", "#00000000", "blue")]
        frames[1].paste("orange", (16, 16, 90, 40))
        text = PngImagePlugin.PngInfo()
        text.add_text("Comment", "Example artist")
        for fmt, options in [
            ("GIF", {"comment": b"Example artist"}),
            ("PNG", {"pnginfo": text}),
            ("WEBP", {"xmp": b"Example artist"}),
        ]:
            with self.subTest(fmt=fmt):
                buffer = BytesIO()
                frames[0].save(buffer, fmt, save_all=True, append_images=frames[1:],
                               duration=[80, 130, 210], loop=3, **options)
                original = buffer.getvalue()
                self.assertIn(b"Example", original)
                clean = self.serialize(original, fmt)
                self.assertNotIn(b"Example", clean)
                self.assertEqual(snapshot(clean), snapshot(original))

    def test_truncated_animation_is_rejected_even_when_the_first_frame_opens(self):
        buffer = BytesIO()
        first = Image.new("RGB", (128, 128), "green")
        second = Image.new("RGB", first.size, "blue")
        first.save(buffer, "GIF", save_all=True, append_images=[second])
        broken = SimpleUploadedFile("photo.gif", buffer.getvalue()[:-12])
        serializer = ImageUploadSerializer(data={"folder": "avatars", "image": broken})
        self.assertFalse(serializer.is_valid())
        self.assertIn("image", serializer.errors)

    def test_clean_inputs_keep_identical_bytes(self):
        for fmt in ("JPEG", "PNG", "GIF", "WEBP"):
            with self.subTest(fmt=fmt):
                buffer = BytesIO()
                Image.new("RGB", (128, 128), "green").save(buffer, fmt)
                self.assertEqual(self.serialize(buffer.getvalue(), fmt), buffer.getvalue())
