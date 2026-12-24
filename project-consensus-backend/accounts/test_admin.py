from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.urls import reverse

from .admin import ProfileAdmin
from .models import Profile

User = get_user_model()


class ProfileAdminTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create(username="owner", is_staff=True, is_superuser=True)
        self.client.force_login(self.staff)
        self.add_url = reverse("admin:accounts_profile_add")
        self.data = {
            "nickname": "Pine", "username": "member", "email": "new@example.org",
            "password": "  7 Maple! bright 64  ", "is_account_active": "on",
        }

    def test_creation_validates_password_and_never_adopts_an_existing_login(self):
        old = User.objects.create(username="legacy", email="old@example.org")
        for changes, field in (
            ({"password": "123"}, "password"),
            ({"username": old.username}, "username"),
            ({"email": old.email.upper()}, "email"),
            ({"username": old.email}, "username"),
        ):
            with self.subTest(field=field):
                result = self.client.post(self.add_url, {**self.data, **changes})
                self.assertEqual(result.status_code, 200)
                self.assertIn(field, result.context["adminform"].form.errors)
        self.assertFalse(Profile.objects.exists())

    def test_profile_belongs_to_new_account_and_cannot_be_reassigned(self):
        result = self.client.post(self.add_url, self.data)
        self.assertEqual(result.status_code, 302)
        profile = Profile.objects.get()
        self.assertTrue(profile.user.check_password(self.data["password"]))
        original_user = profile.user_id
        change = reverse("admin:accounts_profile_change", args=[profile.pk])
        result = self.client.post(change, {"user": self.staff.pk, "nickname": "Pine", "is_account_active": "on"})
        self.assertEqual(result.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.user_id, original_user)

    def test_profile_permissions_do_not_grant_account_creation_or_staff_access(self):
        from django.contrib.auth.models import Permission

        moderator = User.objects.create(username="moderator", is_staff=True)
        moderator.user_permissions.add(Permission.objects.get(codename="add_profile", content_type__app_label="accounts"))
        request = RequestFactory().get(self.add_url)
        request.user = moderator
        profiles = ProfileAdmin(Profile, admin.site)
        self.assertFalse(profiles.has_add_permission(request))
        self.assertFalse(profiles.has_delete_permission(request))
        Profile.objects.create(user=self.staff, nickname="Admin")
        self.assertFalse(profiles.get_queryset(request).exists())
