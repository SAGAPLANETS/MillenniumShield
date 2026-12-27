"""Parse one explicit browser origin. Never infer trust from request headers."""

from urllib.parse import urlsplit

from django.http.request import split_domain_port


def browser_origin(value):
    if not value.isascii() or not value.isprintable() or " " in value:
        return None
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        return None
    if url.scheme not in ("http", "https") or url.path not in ("", "/"):
        return None
    if "?" in value or "#" in value or not split_domain_port(url.netloc)[0]:
        return None
    if port == 0:
        return None
    host = url.netloc.lower()
    if port is not None:
        host = host.rsplit(":", 1)[0]
        if port != (80 if url.scheme == "http" else 443):
            host += f":{port}"
    return f"{url.scheme}://{host}"
