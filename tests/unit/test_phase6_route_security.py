"""Every account-facing OpenAPI operation requires a browser session."""

from crawlmind.config import Settings
from crawlmind.main import create_app


def test_public_route_inventory() -> None:
    paths = create_app(Settings()).openapi()["paths"]
    public = {
        ("get", "/api/v1/health"),
        ("get", "/api/v1/health/live"),
        ("get", "/api/v1/health/ready"),
        ("get", "/api/v1/auth/options"),
        ("post", "/api/v1/auth/register"),
        ("post", "/api/v1/auth/login"),
    }
    actual = set()
    for path, operations in paths.items():
        for method, operation in operations.items():
            if (method, path) in public:
                actual.add((method, path))
            else:
                assert operation["security"] == [{"BrowserSession": []}], (method, path)
    assert actual == public
