"""Directory identity rules shared by offline review, teacher and course releases."""
import re
from urllib.parse import urlsplit, urlunsplit

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

PROFILE_FIELDS = (
    "title", "avatar_url", "phone", "office", "office_hours", "website_name", "website_url",
    "profile_url", "scholars_hub_url", "biography", "research_interests",
    "academic_and_professional_experience", "professional_qualifications", "tags", "languages",
    "years_experience", "orcid_id", "orcid_url", "scopus_id", "scopus_url", "researcherid_id", "researcherid_url",
)


class TeacherSyncError(ValueError):
    pass


def canonical_url(value: str) -> str:
    parts = urlsplit(value.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query, ""))


def personal_profile_identifier(value: str) -> str:
    """Only official personal-page URLs can nominate an existing UUID.

    An external homepage remains a usable source field/reference. Equality to
    an old reference is not independent person ownership evidence. This shape
    check also excludes generic official roster URLs and URL credentials;
    it does not fetch a page or certify whose name appears on that page.
    """
    if not value:
        return ""
    parts = urlsplit(value.strip())
    host = (parts.hostname or "").lower()
    if (parts.scheme.lower() not in {"http", "https"}
            or parts.username is not None or parts.password is not None
            or not (host == "polyu.edu.hk" or host.endswith(".polyu.edu.hk"))):
        return ""
    path = [item.casefold() for item in parts.path.split("/") if item]
    rosters = {"academic-staff", "academic-and-teaching-staff", "academic-and-research-staff",
               "supporting-staff", "administrative-staff", "technical-staff", "research-staff",
               "research-students", "academic-advisors", "honorary-staff", "people", "persons", "person"}
    for index, segment in enumerate(path):
        remaining = len(path) - index - 1
        if ((segment == "people" and remaining >= 2)
                or (segment in {"persons", "person"} and remaining == 1)):
            if path[-1] not in rosters:
                return canonical_url(value)
    return ""


def name_tokens(value: str) -> tuple[str, ...]:
    titles = {"prof", "professor", "dr", "mr", "mrs", "ms", "miss", "associate", "assistant", "asst", "assoc", "ir"}
    return tuple(sorted(token for token in re.findall(r"[^\W_]+", value.casefold()) if token not in titles))


def email_identifier(value: str) -> str:
    """Retain malformed published email as evidence, never as an identity key."""
    try:
        validate_email(value)
    except ValidationError:
        return ""
    return value.casefold()


def teacher_identifiers(teacher) -> dict[str, str]:
    return {"email": email_identifier(teacher.email), "profile_url": canonical_url(teacher.profile_url) if teacher.profile_url else "",
            "orcid": teacher.orcid_id.strip(), "scopus": teacher.scopus_id.strip(), "researcherid": teacher.researcherid_id.strip()}
