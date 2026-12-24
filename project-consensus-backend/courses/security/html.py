from core.rich_text import REVIEW, TEXT, clean_html


def sanitize_course_review_html(html: str) -> str:
    return clean_html(html, REVIEW)


def sanitize_course_text_html(html: str) -> str:
    return clean_html(html, TEXT)
