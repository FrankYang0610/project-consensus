from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import RequestFactory, TestCase, override_settings
from rest_framework.test import APIClient

from accounts.models import Profile
from forum.models import ForumPost, ForumPostComment
from .models import WikiCategory, WikiPage


@override_settings(DEFAULT_CONTENT_LANGUAGE="zh-CN")
class StaffPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create(username="editor", is_staff=True)
        cls.page = WikiPage.objects.create(author=cls.staff, title="Guide", slug="guide", content="Start", status="published")
        cls.draft = WikiPage.objects.create(
            author=cls.staff, title="Draft", slug="guide", content="In progress", language="en",
            status="draft", translation_group=cls.page.translation_group,
        )
        cls.url = "/api/wiki/pages/guide/"
        cls.drafts = "/api/wiki/pages/drafts/"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.staff)

    def grant(self, *codes):
        self.staff.user_permissions.add(*Permission.objects.filter(codename__in=codes))
        self.staff = get_user_model().objects.get(pk=self.staff.pk)
        self.client.force_authenticate(self.staff)

    def test_staff_without_wiki_permissions_has_public_access_only(self):
        self.assertEqual(self.client.get(self.url).json()["translations"], [])
        self.assertEqual(self.client.get(self.url, {"language": "en"}).status_code, 404)
        self.assertEqual(self.client.get(self.drafts).status_code, 403)
        self.assertEqual(self.client.post(self.url + "unpublish/").status_code, 403)
        self.assertEqual(self.client.post("/api/wiki/categories/", {"name": "New"}).status_code, 403)
        self.assertEqual(self.client.post("/api/wiki/pages/", {}).status_code, 403)
        self.assertEqual(self.client.delete(self.url).status_code, 403)

    def test_reader_sees_draft_but_cannot_edit_or_publish(self):
        self.grant("view_wikipage")
        self.assertEqual(self.client.get(self.drafts).status_code, 200)
        self.assertEqual(self.client.get(self.url).json()["title"], "Guide")
        self.assertEqual(self.client.get(self.url, {"language": "en"}).json()["title"], "Draft")
        self.assertEqual(self.client.post(self.url + "publish/?language=en").status_code, 403)
        self.assertEqual(self.client.patch(self.url, {"title": "Changed"}).status_code, 403)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, "draft")

    def test_publication_with_multiple_locales_requires_a_target_language(self):
        self.grant("change_wikipage")
        result = self.client.post(self.url + "unpublish/")
        self.assertEqual(result.status_code, 400)
        self.assertIn("language", result.json())
        self.page.refresh_from_db()
        self.assertEqual(self.page.status, "published")
        self.assertEqual(self.client.get(self.url).json()["title"], "Guide")

    def test_publication_requires_change_not_add_permission(self):
        self.grant("add_wikipage")
        self.assertEqual(self.client.post(self.url + "unpublish/").status_code, 403)
        self.grant("change_wikipage")
        self.assertEqual(self.client.post(self.url + "publish/?language=en").json()["status"], "published")
        self.assertEqual(self.client.post(self.url + "unpublish/?language=en").json()["status"], "draft")
        self.assertEqual(self.client.delete(self.url).status_code, 403)
        self.assertEqual(self.client.get(self.url).json()["status"], "published")

    def test_view_only_admin_actions_never_modify_data(self):
        request = RequestFactory().get("/admin/")
        protected = [Profile, ForumPost, ForumPostComment, WikiCategory, WikiPage]
        self.grant(*(f"view_{model._meta.model_name}" for model in protected))
        request.user = self.staff
        for model in protected:
            with self.subTest(model=model):
                model_admin = admin.site.get_model_admin(model)
                self.assertTrue(model_admin.has_view_permission(request))
                self.assertEqual(model_admin.get_actions(request), {})
        self.grant("change_wikipage")
        request.user = self.staff
        actions = admin.site.get_model_admin(WikiPage).get_actions(request)
        self.assertEqual(set(actions), {"publish_pages", "unpublish_pages"})
