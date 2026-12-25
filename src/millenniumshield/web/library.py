"""Render archived chapters while keeping the original Markdown unchanged."""

import re

import markdown
import nh3
from markdown.extensions.toc import slugify_unicode

# The v1 case library uses GitHub-style heading fragments. Match the stable
# case/section number so punctuation and translated titles do not break links.
SECTION = re.compile(r"^(c\d\d|b|21|22)(?:-|$)")


def heading(title, separator):
    slug = slugify_unicode(title, separator)
    token = SECTION.match(slug)
    return "kb-" + (token[1] if token else slug)


def render_chapter(docs, idx):
    by_name = {p.name: i for i, p in enumerate(docs)}

    def link(match):
        label, name, fragment = match.groups()
        if name in by_name:
            token = SECTION.match(fragment or "")
            anchor = f"#kb-{token[1]}" if token else ""
            return f"[{label}](/knowledge/?book={by_name[name]}{anchor})"
        if name.endswith(".py") and "://" not in name:
            return f"`{label}`（旧版脚本）"
        return match[0]

    text = docs[idx].read_text(encoding="utf-8-sig")
    text = re.sub(r"\[([^\]\n]+)\]\(([^#)\n]+)(?:#([^)\n]+))?\)", link, text)
    html = markdown.markdown(
        text,
        extensions=["tables", "fenced_code", "toc"],
        extension_configs={"toc": {"slugify": heading}},
    )
    return nh3.clean(
        html,
        attributes={**nh3.ALLOWED_ATTRIBUTES, "h3": {"id"}},
        url_schemes={"https", "http"},
    )
