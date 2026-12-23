"""Drop photo metadata while retaining the original compressed image data."""
import re
from struct import error as StructError, pack, unpack_from
from zlib import crc32

from PIL import ExifTags, Image


def _orientation(tiff: bytes) -> bytes:
    source = Image.Exif()
    source.load(tiff)
    orientation = source.get(ExifTags.Base.Orientation)
    if orientation not in range(2, 9):
        return b""
    clean = Image.Exif()
    clean[ExifTags.Base.Orientation] = orientation
    return clean.tobytes()


# T.81 annex B. Match length-prefixed segments and EOI, skipping escaped
# bytes (0xff00) and standalone restart markers (0xd0–0xd7) in scans.
_JPEG_MARKER = re.compile(rb"\xff[\xc0-\xcf\xd9-\xfe]")


def _jpeg(data: bytes) -> bytes:
    out = bytearray()
    start = cursor = 0
    while marker := _JPEG_MARKER.search(data, cursor):
        kind = marker[0][1]
        if kind == 0xD9:
            # Motion Photos append video after the primary JPEG.
            if not start:
                return data[:marker.end()]
            out.extend(data[start:marker.end()])
            return bytes(out)

        (size,) = unpack_from(">H", data, marker.end())
        cursor = marker.end() + size
        if size < 2 or cursor > len(data):
            raise ValueError("Invalid JPEG segment length")
        # APP1 (Exif/XMP), APP13 (Photoshop/IPTC), COM. Keep ICC and Adobe.
        if kind not in (0xE1, 0xED, 0xFE):
            continue
        out.extend(data[start:marker.start()])
        start = cursor
        if kind == 0xE1 and data.startswith(b"Exif\x00\x00", marker.end() + 2, cursor):
            exif = _orientation(data[marker.end() + 2:cursor])
            if exif:
                out.extend(b"\xff\xe1" + pack(">H", len(exif) + 2) + exif)
    raise ValueError("Missing JPEG end marker")


def _png(data: bytes) -> bytes:
    out = bytearray(data[:8])
    pos = 8
    while pos < len(data):
        size, kind = unpack_from(">I4s", data, pos)
        end = pos + size + 12
        if end > len(data):
            raise ValueError("Invalid PNG chunk length")
        if kind == b"eXIf":
            # PNG stores the TIFF payload without the six-byte Exif signature.
            exif = _orientation(data[pos + 8:end - 4])[6:]
            if exif:
                out.extend(pack(">I", len(exif)) + kind + exif + pack(">I", crc32(kind + exif)))
        elif kind not in (b"iTXt", b"tEXt", b"zTXt", b"tIME"):
            out.extend(data[pos:end])
        pos = end
    return bytes(out)


def _webp(data: bytes) -> bytes:
    # Only extended WebP has a metadata feature mask (RFC 9649 section 2.7).
    if data[12:16] != b"VP8X":
        return data
    out = bytearray(data[:12])
    pos = 12
    while pos < len(data):
        kind, size = unpack_from("<4sI", data, pos)
        end = pos + 8 + size + size % 2
        if end > len(data):
            raise ValueError("Invalid WebP chunk length")
        if kind == b"VP8X":
            out.extend(data[pos:end])
            out[20] &= ~0x0C  # Clear EXIF and XMP, keep transparency, animation and ICC.
        elif kind == b"EXIF":
            exif = _orientation(data[pos + 8:pos + 8 + size])[6:]
            if exif:
                out[20] |= 0x08
                out.extend(b"EXIF" + pack("<I", len(exif)) + exif)
        elif kind != b"XMP ":
            out.extend(data[pos:end])
        pos = end
    out[4:8] = pack("<I", len(out) - 8)
    return bytes(out)


def _gif(data: bytes) -> bytes:
    # Skip colour tables and image sub-blocks, including all animation frames.
    def palette_size(flags):
        return 3 * (2 << (flags & 7)) if flags & 0x80 else 0

    pos = 13 + palette_size(data[10])
    out = bytearray(data[:pos])
    while data[pos] != 0x3B:
        start = pos
        if data[pos] == 0x21:  # Extension: comment or Adobe XMP application block.
            remove = data[pos + 1] == 0xFE or data.startswith(b"\x21\xff\x0bXMP DataXMP", pos)
            pos += 2
        elif data[pos] == 0x2C:  # Image descriptor, local palette, LZW code size.
            remove = False
            pos += 11 + palette_size(data[pos + 9])
        else:
            raise ValueError("Invalid GIF block")
        while size := data[pos]:
            pos += size + 1
        pos += 1
        if not remove:
            out.extend(data[start:pos])
    out.append(0x3B)
    return bytes(out)


def strip_photo_metadata(data: bytes, image_format: str) -> bytes:
    """Preserve orientation, colour profiles and every compressed image frame."""
    clean = {"JPEG": _jpeg, "PNG": _png, "WEBP": _webp, "GIF": _gif}[image_format]
    try:
        return clean(data)
    except (IndexError, StructError) as exc:
        raise ValueError("Truncated image metadata") from exc
