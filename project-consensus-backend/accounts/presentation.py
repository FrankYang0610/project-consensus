"""Public bylines use the profile nickname. Legacy usernames can be email addresses."""


def public_name(user) -> str:
    profile = getattr(user, "profile", None)
    return profile.nickname if profile and profile.nickname else "?"


def public_author(user) -> dict:
    profile = getattr(user, "profile", None)
    if profile:
        return profile.author_payload
    return {"id": str(user.pk), "name": "?", "avatar": None}
