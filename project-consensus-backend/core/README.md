# Core services

`GET /api/health/` checks that the web process responds. Test external
services independently. Global search is implemented in [search](../search/).
The reviewed catalog commands are documented in
[the teacher release guide](../teachers/INCREMENTAL_SYNC.md).

## Uploading an image

Send a signed-in multipart `POST /api/upload/image/` with a CSRF header,
the `image` file and a required `folder` of `images` or `avatars`.
The endpoint also accepts the CKEditor field `upload` with `?folder=images`.
A success returns `{"url": "https://…"}`. Validation failure returns 400,
throttling returns 429 and a storage outage returns 503.

[ImageUploadSerializer](serializers.py) checks the declared extension against
the detected format, dimensions and size before upload. Default limits are
100 bytes through 5 MiB and 50 million pixels. The supported formats are
JPEG, PNG, GIF and WebP. The server assigns the MIME type. Limit request
size at the ingress as well, with room for multipart framing.

Before saving a new upload, [photo metadata cleanup](image_metadata.py)
removes common location, device and author fields. It keeps the Exif
orientation when needed, ICC profiles, compressed frame data and animation
timing. JPEG drops APP1, APP13 and comments, PNG drops Exif, text and
timestamps, WebP drops Exif and XMP, and GIF drops XMP and comments.
Private format extensions, visible content and existing objects are outside
this cleanup. The editor uploads on insertion, even before publishing.

Serve files from an isolated HTTPS origin. Use `R2_PUBLIC_DOMAIN` for the
bucket and configure approved image hosts consistently on the backend and
frontend. A public object URL gives access to its bytes. Do not upload
confidential content or assume that file metadata is private.

## Ownership and cleanup

[Storage helpers](utils.py) generate a UUID and a per-file ownership token.
Legacy numeric owner paths are still recognized. Rotating the secret affects
ownership checks, so plan key rotation separately. A downstream CDN approved
for rendering never grants permission to delete objects there.

When a stored reference changes, schedule cleanup on commit. Cleanup checks
the bucket host, canonical path and owner. One PostgreSQL query checks the
teacher directory, profile avatars, Wiki, forum, backups and course reviews
and replies for remaining references. A storage failure is logged separately
from the committed database write. Review abandoned uploads separately.

## Rate limits

The upload view uses DRF user throttling. The default `IMAGE_UPLOAD_RATE`
is 100/hour. Configure a shared cache and a trusted client IP source for
anonymous endpoints. Application throttles limit ordinary resource use.
Apply hard traffic and size limits at the ingress.
