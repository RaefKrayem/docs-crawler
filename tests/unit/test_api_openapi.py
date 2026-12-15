from importlib.metadata import version

from fastapi.testclient import TestClient

from docs_crawler.api.app import create_app
from docs_crawler.api.settings import ApiSettings

SETTINGS = ApiSettings(
    jwt_secret="s" * 32,
    admin_username="admin",
    admin_password="admin-password-1",
    viewer_username="viewer",
    viewer_password="viewer-password-1",
)
ADMIN_ONLY = {
    ("post", "/api/crawls"),
    ("get", "/api/dlq"),
    ("post", "/api/dlq/{dead_letter_id}/retry"),
}


def operations() -> dict[tuple[str, str], dict[str, object]]:
    spec = TestClient(create_app(SETTINGS)).get("/api/openapi.json").json()
    return {(method, path): op for path, ops in spec["paths"].items() for method, op in ops.items()}


def test_every_endpoint_has_a_tag_and_a_summary() -> None:
    for key, op in operations().items():
        assert op.get("tags"), key
        assert op.get("summary"), key


def test_the_admin_only_endpoints_say_so() -> None:
    marked = {key for key, op in operations().items() if "Admin only" in str(op.get("description"))}
    assert marked == ADMIN_ONLY


def test_all_the_endpoints_the_ui_needs_are_there() -> None:
    assert {path for _, path in operations()} >= {
        "/api/health",
        "/api/auth/login",
        "/api/auth/refresh",
        "/api/auth/logout",
        "/api/auth/me",
        "/api/search",
        "/api/search/hybrid",
        "/api/ask",
        "/api/ask/{ask_id}",
        "/api/graph/nodes",
        "/api/graph/nodes/{node_id}/neighbors",
        "/api/documents",
        "/api/documents/{document_id}",
        "/api/documents/{document_id}/versions",
        "/api/documents/{document_id}/linked-from",
        "/api/pages/{page_id}/raw",
        "/api/crawls",
        "/api/crawls/{crawl_id}",
        "/api/dlq",
        "/api/dlq/{dead_letter_id}/retry",
    }


def test_the_docs_show_the_released_version() -> None:
    spec = TestClient(create_app(SETTINGS)).get("/api/openapi.json").json()
    assert spec["info"]["version"] == version("docs-crawler")
