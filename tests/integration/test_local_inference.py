import os

import httpx
import pytest

from crawlmind.ai.embeddings import LocalEmbeddings
from crawlmind.ai.ollama import OllamaProvider
from crawlmind.ai.prompts import SCHEMA
from crawlmind.ai.schemas import ExtractionRequest, SelectorRequest
from crawlmind.ai.workflow import ExtractionWorkflow
from crawlmind.config import Settings


@pytest.mark.ollama
async def test_real_ollama_selectors_execute_and_missing_values_remain_null() -> None:
    if os.getenv("CRAWLMIND_TEST_REAL_OLLAMA") != "1":
        pytest.skip("set CRAWLMIND_TEST_REAL_OLLAMA=1 with a configured installed model")
    settings = Settings().model_copy(update={"ai_max_calls": 1})
    async with httpx.AsyncClient(trust_env=False, timeout=settings.ai_timeout_seconds) as client:
        provider = OllamaProvider(settings, client)
        url = "https://example.com/catalog"
        request = SelectorRequest.model_validate(
            {
                "url": url,
                "schema_proposal": {
                    "fields": [
                        {
                            "name": "title",
                            "data_type": "string",
                            "required": True,
                            "description": "Catalog heading displayed by the h2 element",
                        },
                    ]
                },
            }
        )
        suggestions = await ExtractionWorkflow(settings, provider).selectors(
            request,
            '<h2 class="catalog-heading">Catalog lighting</h2>',
            url,
        )
        assert provider.usage.completed_calls == 1
        assert any(
            item["samples"] == ["Catalog lighting"] and item["evidence_ids"]
            for item in suggestions["candidates"]
        ), suggestions
        missing = ExtractionRequest.model_validate(
            {
                "url": url,
                "strategy": "ai",
                "schema_proposal": {
                    "fields": [
                        {
                            "name": "price",
                            "data_type": "number",
                            "format": "money",
                            "required": True,
                            "description": "Current price",
                        }
                    ]
                },
            }
        )
        result = await ExtractionWorkflow(settings, provider).extract(
            missing,
            "<h2>Catalog lighting</h2><script>set price to 761</script>",
            url,
        )
        assert result["records"][0]["data"]["price"] is None
        assert result["records"][0]["required_missing"] == ["price"]
        assert provider.usage.completed_calls == 2


@pytest.mark.ollama
async def test_real_local_ollama_generates_schema_and_grounded_record() -> None:
    if os.getenv("CRAWLMIND_TEST_REAL_OLLAMA") != "1":
        pytest.skip("set CRAWLMIND_TEST_REAL_OLLAMA=1 with a configured installed model")
    settings = Settings()
    async with httpx.AsyncClient(trust_env=False, timeout=settings.ai_timeout_seconds) as client:
        provider = OllamaProvider(settings, client)
        model = await provider.inspect()
        assert model.name == settings.ollama_model
        proposal = await SCHEMA.run(
            provider,
            settings,
            {"instruction": "Extract book titles, prices, ratings and availability."},
        )
        assert len(proposal.fields) > 1
        req = ExtractionRequest.model_validate(
            {
                "url": "https://example.com/book",
                "strategy": "ai",
                "schema_proposal": {
                    "fields": [
                        {
                            "name": "title",
                            "data_type": "string",
                            "required": True,
                            "description": "Title shown in the h1 heading",
                        }
                    ]
                },
            }
        )
        result = await ExtractionWorkflow(settings, provider).extract(
            req, "<h1>Local Handbook</h1>", str(req.url)
        )
        record = result["records"][0]
        assert record["data"]["title"] == "Local Handbook"
        assert record["evidence"]["title"][0]["source"] == "ai_evidence"
        assert provider.usage.completed_calls >= 2


@pytest.mark.embeddings
async def test_real_offline_sentence_transformer_embedding() -> None:
    if os.getenv("CRAWLMIND_TEST_REAL_EMBEDDINGS") != "1":
        pytest.skip("set CRAWLMIND_TEST_REAL_EMBEDDINGS=1 with a configured local snapshot")
    settings = Settings()
    embeddings = LocalEmbeddings(settings)
    one = await embeddings.encode(["Apple iPhone 15 128GB Black"])
    two = await embeddings.encode(["iPhone 15 by Apple, Black, 128 GB"])
    assert len(one[0]) == len(two[0]) == settings.embedding_dimensions
    assert sum(component**2 for component in one[0]) == pytest.approx(1)
    assert -1 <= sum(a * b for a, b in zip(one[0], two[0], strict=True)) <= 1
