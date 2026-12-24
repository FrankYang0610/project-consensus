from django.contrib import admin
from django.contrib.admin import widgets
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UsernameField
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.forms import CharField, EmailField, ModelForm, PasswordInput
from django.utils import timezone

from core.validators import get_allowed_image_hosts, is_image_url

from .models import Profile


User = get_user_model()


class ProfileAdminForm(ModelForm):
    """Custom form for Profile admin that allows creating User when creating Profile."""
    
    # Define User creation fields at class level so Django admin validation passes.
    # These will be removed in __init__ when editing an existing Profile.
    username = UsernameField(
        max_length=150,
        validators=User._meta.get_field("username").validators,
        widget=widgets.AdminTextInputWidget(),
    )
    email = EmailField(
        required=False,
        widget=widgets.AdminEmailInputWidget(),
        help_text="Optional. Email address for the user account.",
    )
    password = CharField(
        strip=False,
        widget=PasswordInput(attrs={"class": "vTextField"}),
        help_text="Raw passwords are not stored, so there is no way to see this user's password.",
    )
    
    class Meta:
        model = Profile
        exclude = ("user",)
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # When editing an existing Profile, remove User creation fields
        if self.instance.pk:
            self.fields.pop("username", None)
            self.fields.pop("email", None)
            self.fields.pop("password", None)

    def clean_avatar_url(self):
        avatar = self.cleaned_data["avatar_url"]
        if avatar and not is_image_url(avatar, get_allowed_image_hosts()):
            raise ValidationError("Use an HTTPS URL on an allowed image host.")
        return avatar

    def clean(self):
        data = super().clean()
        if self.instance.pk:
            return data

        username = data.get("username", "")
        email = data.get("email", "")
        if username and User.objects.filter(Q(username=username) | Q(email__iexact=username)).exists():
            self.add_error("username", "This sign-in name is already in use.")
        if email and User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exists():
            self.add_error("email", "This address is already in use.")
        if password := data.get("password"):
            try:
                validate_password(password, User(username=username, email=email))
            except ValidationError as error:
                self.add_error("password", error)
        return data


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    """
    Profile Admin Interface

    Provides a comprehensive interface for managing user profiles with filters,
    search, and useful displays.
    
    Supports creating new accounts (User + Profile) together.
    """
    form = ProfileAdminForm
    
    list_display = (
        "id",
        "nickname",
        "user_username",
        "user_email",
        "pronouns",
        "is_account_active",
        "forum_posts_count",
        "forum_post_comments_count",
        "course_reviews_count",
        "last_nickname_updated_at",
    )
    list_filter = (
        "is_account_active",
        "show_forum_posts_publicly",
        "show_forum_post_comments_publicly",
        "show_course_reviews_publicly",
    )
    search_fields = ("nickname", "user__username", "user__email")
    readonly_fields = (
        "user",
        "id",
        "forum_posts_count",
        "forum_post_comments_count",
        "course_reviews_count",
        "last_nickname_updated_at",
        "days_until_nickname_change",
    )
    list_select_related = ["user"]

    def has_add_permission(self, request):
        return super().has_add_permission(request) and request.user.has_perm("auth.add_user")

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if request.user.is_superuser:
            return queryset
        return queryset.filter(Q(user=request.user) | Q(user__is_staff=False, user__is_superuser=False))

    def has_delete_permission(self, request, obj=None):
        # Removing just the profile would reset suspension and public visibility.
        return False

    def get_fieldsets(self, request, obj=None):
        """Dynamic fieldsets: show User creation fields when creating new Profile."""
        if obj is None:  # Creating new Profile
            return (
                ("User Account (New)", {
                    "fields": ("username", "email", "password"),
                    "description": "Create a new user account.",
                }),
                ("Profile Info", {
                    "fields": ("nickname", "avatar_url", "pronouns"),
                }),
                ("Privacy Settings", {
                    "fields": (
                        "show_forum_posts_publicly",
                        "show_forum_post_comments_publicly",
                        "show_course_reviews_publicly",
                    ),
                }),
                ("Account Status", {
                    "fields": ("is_account_active",),
                }),
            )
        else:  # Editing existing Profile
            return (
                ("User", {
                    "fields": ("id", "user"),
                }),
                ("Profile Info", {
                    "fields": ("nickname", "avatar_url", "pronouns"),
                }),
                ("Privacy Settings", {
                    "fields": (
                        "show_forum_posts_publicly",
                        "show_forum_post_comments_publicly",
                        "show_course_reviews_publicly",
                    ),
                }),
                ("Account Status", {
                    "fields": ("is_account_active",),
                }),
                ("Stats (Read-only)", {
                    "fields": (
                        "forum_posts_count",
                        "forum_post_comments_count",
                        "course_reviews_count",
                    ),
                }),
                ("Nickname Update", {
                    "fields": ("last_nickname_updated_at", "days_until_nickname_change"),
                }),
            )

    @admin.display(description="Username", ordering="user__username")
    def user_username(self, obj):
        return obj.user.username

    @admin.display(description="Email", ordering="user__email")
    def user_email(self, obj):
        return obj.user.email or "-"

    @admin.display(description="Days Until Nickname Change Allowed")
    def days_until_nickname_change(self, obj):
        days = obj.days_until_nickname_update_allowed()
        if days is None:
            return "Can change now"
        return f"{days} days remaining"

    actions = ["activate_accounts", "deactivate_accounts"]

    @admin.action(permissions=["change"], description="Activate selected accounts")
    def activate_accounts(self, request, queryset):
        """Activate selected accounts"""
        updated = queryset.update(is_account_active=True)
        self.message_user(request, f"{updated} accounts activated.")

    @admin.action(permissions=["change"], description="Deactivate selected accounts")
    def deactivate_accounts(self, request, queryset):
        """Deactivate selected accounts"""
        updated = queryset.update(is_account_active=False)
        self.message_user(request, f"{updated} accounts deactivated.")

    def save_model(self, request, obj, form, change):
        """
        Override save to:
        1. Create User when creating new Profile (if username/password provided, email is optional)
        2. Reset nickname cooldown when admin changes nickname.
        """
        if not change:
            obj.user = User.objects.create_user(
                username=form.cleaned_data["username"],
                email=form.cleaned_data["email"],
                password=form.cleaned_data["password"],
            )

        if change and "nickname" in form.changed_data:
            obj.last_nickname_updated_at = timezone.now()
        
        super().save_model(request, obj, form, change)

