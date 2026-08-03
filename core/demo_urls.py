import os


DEFAULT_DEMO_BASE_URL = "http://127.0.0.1:8000"


def build_demo_absolute_url(path, request=None):
    configured_base_url = os.getenv("DEMO_BASE_URL", "").strip()
    if configured_base_url:
        return f"{configured_base_url.rstrip('/')}/{path.lstrip('/')}"
    if request is not None:
        return request.build_absolute_uri(path)
    return f"{DEFAULT_DEMO_BASE_URL}/{path.lstrip('/')}"
