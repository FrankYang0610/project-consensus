from core.rich_text import FORUM, clean_html


def sanitize_forum_html(html: str) -> str:
    return clean_html(html, FORUM)
