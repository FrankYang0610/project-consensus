from pathlib import Path

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.validators import FileExtensionValidator
from PIL import Image
from rest_framework import serializers

from .image_metadata import strip_photo_metadata

FORMATS = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "gif": "GIF", "webp": "WEBP"}


class ImageUploadSerializer(serializers.Serializer):
    image = serializers.FileField(
        validators=[FileExtensionValidator(allowed_extensions=settings.ALLOWED_IMAGE_EXTENSIONS)]
    )
    folder = serializers.ChoiceField(choices=sorted(settings.ALLOWED_UPLOAD_FOLDERS))

    def validate_image(self, value):
        if not 100 <= value.size <= settings.MAX_IMAGE_SIZE:
            raise serializers.ValidationError(f"Image size must be between 100 and {settings.MAX_IMAGE_SIZE} bytes.")

        expected = FORMATS.get(Path(value.name).suffix[1:].lower())
        if not expected:
            raise serializers.ValidationError("Unsupported image format.")
        try:
            with Image.open(value, formats=[expected]) as image:
                if image.width * image.height > settings.MAX_IMAGE_PIXELS:
                    raise serializers.ValidationError("Image resolution exceeds the allowed pixel count.")
                if expected == "PNG":
                    image.verify()  # Check every chunk's CRC.
                else:
                    # JPEG verify() doesn't read the compressed data. Decode a
                    # reduced preview when the decoder supports it.
                    image.draft("RGB", (1024, 1024))
                    image.load()
            value.seek(0)
            data = strip_photo_metadata(value.read(), expected)
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
            raise serializers.ValidationError("Invalid image or mismatched extension.") from exc

        return SimpleUploadedFile(value.name, data, content_type=Image.MIME[expected])
