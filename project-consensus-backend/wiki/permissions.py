"""Django model permissions for editors. Published pages are public."""
from rest_framework import permissions


def can_view_drafts(user) -> bool:
    return user.is_staff and (user.has_perm("wiki.view_wikipage") or user.has_perm("wiki.change_wikipage"))


class WikiPermissions(permissions.BasePermission):
    def has_permission(self, request, view):
        if view.action == "drafts":
            return can_view_drafts(request.user)
        if request.method in permissions.SAFE_METHODS:
            return True
        if not request.user.is_staff:
            return False

        # Both publication actions edit an existing page via POST.
        operation = {"create": "add", "destroy": "delete"}.get(view.action, "change")
        return request.user.has_perm(f"wiki.{operation}_{view.queryset.model._meta.model_name}")
