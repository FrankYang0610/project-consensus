from io import BytesIO
from unittest.mock import patch
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.test import TestCase, override_settings
from PIL import ExifTags, Image
from rest_framework.test import APIClient

from accounts.models import Profile
from courses.models import Course, CourseReview
from courses.security.html import sanitize_course_review_html
from forum.models import ForumPost
from forum.services.forum_miscellaneous import delete_post_and_cleanup_images
from teachers.models import Teacher
from wiki.models import WikiPage

from .utils import cleanup_removed_images, delete_storage_object_by_url
from .validators import storage_host

HOST = "media.example.org"
STORAGES = {
    **settings.STORAGES,
    "default": {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {"custom_domain": HOST},
    },
}


def image_file(name="picture.png", fmt="PNG"):
    data = BytesIO()
    Image.new("RGB", (128, 128), "green").save(data, fmt)
    return SimpleUploadedFile(name, data.getvalue(), content_type="application/octet-stream")


@override_settings(STORAGES=STORAGES)
class MediaTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("writer")
        Profile.objects.create(user=self.user, nickname="Writer", forum_posts_count=1)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = f"https://{HOST}/images/{self.user.pk}/abc.jpg"

    @patch("core.utils.default_storage")
    def test_new_keys_are_per_upload_and_support_all_image_formats(self, storage):
        storage.save.side_effect = lambda name, file: name
        storage.url.side_effect = lambda name: f"https://{HOST}/{name}"
        owners = set()
        for fmt, ext in [("JPEG", "jpg"), ("PNG", "png"), ("GIF", "gif"), ("WEBP", "webp")]:
            with self.subTest(fmt=fmt):
                result = self.client.post("/api/upload/image/?folder=images",
                                          {"upload": image_file(f"local.{ext}", fmt)}, format="multipart")
                self.assertEqual(result.status_code, 200, result.data)
                url = result.data["url"]
                segment = urlsplit(url).path.split("/")[2]
                self.assertNotEqual(segment, str(self.user.pk))
                owners.add(segment)
                self.assertFalse(delete_storage_object_by_url(url, owner_user_id=self.user.pk + 1))
                self.assertTrue(delete_storage_object_by_url(url, owner_user_id=self.user.pk))
        self.assertEqual(len(owners), 4)

    @patch("core.utils.default_storage")
    def test_avatar_and_editor_send_only_cleaned_images_to_storage(self, storage):
        storage.url.return_value = self.url
        tags = Image.Exif()
        tags[ExifTags.Base.Model] = "Example camera"
        tags[ExifTags.Base.Orientation] = 8
        original = BytesIO()
        Image.new("RGB", (160, 128), "navy").save(original, "JPEG", exif=tags.tobytes())
        for folder in ("avatars", "images"):
            with self.subTest(folder=folder):
                photo = SimpleUploadedFile("photo.jpg", original.getvalue())
                response = self.client.post("/api/upload/image/", {"folder": folder, "image": photo})
                self.assertEqual(response.status_code, 200)
                path, saved = storage.save.call_args.args
                self.assertTrue(path.startswith(folder + "/"))
                self.assertEqual(saved.content_type, "image/jpeg")
                with Image.open(saved) as image:
                    self.assertEqual(dict(image.getexif()), {ExifTags.Base.Orientation: 8})

    @patch("core.utils.default_storage")
    def test_upload_validates_size_format_dimensions_and_folder_before_storage(self, storage):
        storage.url.return_value = self.url
        jpeg = image_file("picture.jpg", "JPEG")
        truncated = SimpleUploadedFile("broken.jpg", jpeg.read()[:-64], content_type="image/jpeg")
        for file, folder in [(image_file("picture.gif"), "avatars"), (image_file(), "extra"), (truncated, "images")]:
            self.assertEqual(self.client.post("/api/upload/image/", {"image": file, "folder": folder}).status_code, 400)
        for limits in ({"MAX_IMAGE_SIZE": 120}, {"MAX_IMAGE_PIXELS": 64}):
            with self.settings(**limits):
                result = self.client.post("/api/upload/image/", {"image": image_file(), "folder": "avatars"})
                self.assertEqual(result.status_code, 400)
        storage.save.assert_not_called()

    @patch("core.utils.default_storage")
    def test_storage_errors_are_not_returned_to_clients(self, storage):
        storage.save.side_effect = OSError("internal storage details")
        with self.assertLogs("core.views_upload", "ERROR"):
            result = self.client.post("/api/upload/image/", {"image": image_file(), "folder": "avatars"})
        self.assertNotContains(result, "internal storage details", status_code=503)

    @patch("core.utils.default_storage")
    def test_only_owned_unreferenced_files_can_be_removed(self, storage):
        self.assertEqual(storage_host(), HOST)
        self.assertFalse(delete_storage_object_by_url(self.url, owner_user_id=self.user.pk + 1))
        html = f'<img src="{self.url}">'
        post = ForumPost.objects.create(author=self.user, title="Shared", content=html)
        self.assertFalse(delete_storage_object_by_url(self.url, owner_user_id=self.user.pk))
        with self.captureOnCommitCallbacks(execute=True):
            delete_post_and_cleanup_images(post=post)
            storage.delete.assert_not_called()
        storage.delete.assert_called_once_with(f"images/{self.user.pk}/abc.jpg")

    @patch("core.utils.default_storage")
    def test_wiki_and_directory_references_protect_shared_media(self, storage):
        WikiPage.objects.create(author=self.user, title="Guide", slug="guide", content=f"![Campus]({self.url})")
        with self.assertNumQueries(1):
            self.assertFalse(delete_storage_object_by_url(self.url, owner_user_id=self.user.pk))

        avatar = self.url.replace("abc.jpg", "abc123.png")
        Teacher.objects.create(name="Example", email="teacher@example.org", avatar_url=avatar)
        with self.assertNumQueries(1):
            self.assertFalse(delete_storage_object_by_url(avatar, owner_user_id=self.user.pk))
        storage.delete.assert_not_called()

    @patch("core.utils.default_storage")
    def test_rollback_has_no_external_side_effect(self, storage):
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                cleanup_removed_images(f'<img src="{self.url}">', "", owner_user_id=self.user.pk)
                transaction.set_rollback(True)
        storage.delete.assert_not_called()

    def test_course_read_applies_policy_without_mutating_legacy_data(self):
        course = Course.objects.create(subject_code="AAA", title="Class", term_year=2026, term_semester="spring")
        text = f'<p>keep <strong>text</strong></p><img src="{self.url}"><img src="https://elsewhere.example.org/a.png">'
        review = CourseReview.objects.create(course=course, author=self.user, content=text, only_text=True)
        response = self.client.get(f"/api/reviews/{review.pk}/")
        self.assertEqual(response.data["content"], sanitize_course_review_html(text))
        self.assertIn(self.url, response.data["content"])
        self.assertNotIn("elsewhere", response.data["content"])
        review.refresh_from_db()
        self.assertEqual(review.content, text)

    def test_profile_patch_and_privacy_flag_do_not_replace_counters(self):
        response = self.client.patch("/api/accounts/profile/", {"show_forum_posts_publicly": False}, format="json")
        self.assertEqual(response.status_code, 200)
        profile = Profile.objects.get(user=self.user)
        self.assertEqual(profile.forum_posts_count, 1)
        self.assertFalse(profile.show_forum_posts_publicly)
