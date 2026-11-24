import httpx
from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError

from crawlmind.api.errors import install_error_handlers


async def test_database_exception_response_does_not_leak_details() -> None:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/failure")
    async def failure() -> None:
        raise SQLAlchemyError("postgresql://user:secret@database/private")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/failure")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "secret" not in response.text
