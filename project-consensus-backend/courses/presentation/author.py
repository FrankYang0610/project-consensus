"""Course bylines retain the client-facing avatarUrl key."""
from accounts.presentation import public_author


def course_author(item, request_user=None) -> dict:
    if item.is_anonymous and request_user != item.author:
        return {"id": "", "name": "Anonymous", "avatarUrl": None}
    author = public_author(item.author)
    return {"id": author["id"], "name": author["name"], "avatarUrl": author["avatar"]}
