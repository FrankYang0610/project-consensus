"""Media keys, ownership and post-commit cleanup."""
import logging
import re
import uuid
from functools import partial
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q, Value
from django.utils.crypto import salted_hmac

from core.validators import is_image_url, storage_host

logger = logging.getLogger(__name__)


def _owner_token(user_id: int, filename: str, secret: str) -> str:
    # Per-file tokens avoid putting a stable user identifier in anonymous posts.
    return salted_hmac("media.owner", f"{user_id}:{filename}", secret=secret, algorithm="sha256").hexdigest()[:32]


def upload_image_to_r2(file, folder: str, user) -> str:
    """Save a validated upload under a generated, user-bound key."""
    filename = f"{uuid.uuid4()}{Path(file.name).suffix.lower()}"
    token = _owner_token(user.pk, filename, settings.SECRET_KEY)
    path = default_storage.save(f"{folder}/{token}/{filename}", file)
    return default_storage.url(path)


def url_to_storage_path(url: str) -> str | None:
    # Display hosts can include third-party CDNs. Only our bucket is mutable.
    host = storage_host()
    if not host or not is_image_url(url, {host}):
        return None
    path = urlsplit(url).path.removeprefix("/")
    if not re.fullmatch(r"(?:images|avatars)/(?:[0-9]+|[a-f0-9]{32})/[a-f0-9-]+\.(?:jpe?g|gif|png|webp)", path):
        return None
    return path


def _storage_path_belongs_to_user(path: str, user_id: int) -> bool:
    _, owner, filename = path.split("/")
    if owner == str(user_id):  # Previous uploads used the raw account ID.
        return True
    return any(
        owner == _owner_token(user_id, filename, secret)
        for secret in [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]
    )


def _still_in_use(path: str) -> bool:
    from accounts.models import Profile
    from courses.models import CourseReview, CourseReviewReply
    from forum.models import ForumPost, ForumPostComment, ForumPostCommentContentBackup

    from teachers.models import Teacher
    from wiki.models import WikiCategory, WikiPage

    checks = [
        Profile.objects.filter(avatar_url__contains=path),
        Teacher.objects.filter(avatar_url__contains=path),
        WikiPage.objects.filter(Q(content__contains=path) | Q(summary__contains=path)),
        WikiCategory.objects.filter(description__contains=path),
    ]
    for model in (ForumPost, ForumPostComment, ForumPostCommentContentBackup, CourseReview, CourseReviewReply):
        checks.append(model.objects.filter(content__contains=path))

    # A single statement checks all references in the same PostgreSQL snapshot.
    first, *others = (query.order_by().values_list(Value(1)) for query in checks)
    return first.union(*others, all=True).exists()


def delete_storage_object_by_url(url: str, *, owner_user_id: int) -> bool:
    path = url_to_storage_path(url)
    if not path or not _storage_path_belongs_to_user(path, owner_user_id) or _still_in_use(path):
        return False
    try:
        default_storage.delete(path)
    except (BotoCoreError, ClientError, OSError) as exc:
        logger.warning("Media cleanup failed for %s (%s)", path.rsplit("/", 1)[1], type(exc).__name__)
        return False
    return True


class _ImgSrcExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.srcs = set()

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            self.srcs.update(value for key, value in attrs if key == "src" and value)


def extract_image_srcs_from_html(html: str) -> set[str]:
    parser = _ImgSrcExtractor()
    parser.feed(html)
    parser.close()
    return parser.srcs


def cleanup_removed_images(before: str, after: str, *, owner_user_id: int) -> None:
    removed = extract_image_srcs_from_html(before) - extract_image_srcs_from_html(after)
    for src in removed:
        transaction.on_commit(partial(delete_storage_object_by_url, src, owner_user_id=owner_user_id))
