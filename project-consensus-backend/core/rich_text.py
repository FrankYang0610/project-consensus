"""HTML policy for user-authored rich text, including content saved by older clients."""
import bleach

from .validators import get_allowed_image_hosts, is_image_url

TEXT = frozenset("p h1 h2 h3 ul ol li br strong b em i u s code pre blockquote table thead tbody tfoot tr td th".split())
REVIEW = TEXT | {"a", "img"}
FORUM = REVIEW | {"h4", "h5", "h6", "div", "span", "hr", "del", "ins", "sub", "sup"}
ATTRIBUTES = {
    "td": {"colspan", "rowspan", "align"},
    "th": {"colspan", "rowspan", "align"},
    "ol": {"start"},
    "a": {"href", "title"},
    "img": {"alt", "title", "width", "height"},
}


def clean_html(html: str, tags: frozenset[str]) -> str:
    hosts = get_allowed_image_hosts()

    def allow_attribute(tag, name, value):
        if tag == "img" and name == "src":
            return is_image_url(value, hosts)
        if name == "class" and tag in {"code", "pre"}:
            return all(c == "hljs" or c.startswith(("language-", "hljs-")) for c in value.split())
        return name in ATTRIBUTES.get(tag, ())

    return bleach.clean(
        html, tags=tags, attributes=allow_attribute, protocols={"http", "https", "mailto"}, strip=True
    )


def plain_text(html: str) -> str:
    return bleach.clean(html, tags=[], attributes={}, strip=True)
