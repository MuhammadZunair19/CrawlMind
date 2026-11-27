import json
from pathlib import Path

import pytest

from crawlmind.recovery.dom import (
    Document,
    InspectionError,
    candidate_safe,
    field_context,
    inspect_page,
)
from crawlmind.recovery.engine import eligible_changes, rank_candidates, validate_plan
from crawlmind.recovery.evaluation import CONFIG, FIELDS, SCHEMA
from crawlmind.recovery.inspection import network_category
from crawlmind.recovery.schemas import CandidateField, SelectorPlan
from crawlmind.scraping.models import ExtractionField, SelectorKind

DATA = json.loads(Path("tests/fixtures/phase5/development.json").read_text(encoding="utf-8"))
URL = "https://example.com/catalog"


def profile():
    value = inspect_page(
        Document(DATA["reference"], URL), SCHEMA, CONFIG.field_formats, ".product"
    ).profile
    assert value is not None
    return value


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda case: case["name"])
def test_fixture_detection_ranking_and_ground_truth(case) -> None:
    previous = profile()
    doc = Document(case.get("html", DATA["reference"]), URL)
    source = inspect_page(doc, SCHEMA, CONFIG.field_formats, ".product", previous)
    diagnostic = eligible_changes(doc, source, SCHEMA, CONFIG, [previous])
    assert diagnostic.eligible is case["eligible"]
    if not diagnostic.eligible:
        return
    ranked = rank_candidates(SCHEMA, CONFIG, [doc], [previous], diagnostic, 3)
    assert ranked.ambiguous is case.get("ambiguous", False)
    if case["recoverable"]:
        best = ranked.candidates[0]
        plan = inspect_page(doc, best.schema, CONFIG.field_formats, best.plan.container)
        assert not plan.issues
        assert [[row[field] for field in FIELDS] for row in plan.records] == case["expected"]
        assert best.records == 2 and best.independent_samples == 1


def test_value_changes_do_not_change_structural_fingerprint() -> None:
    original = profile()
    changed = DATA["reference"].replace("$799", "$749").replace("Laptop A", "Laptop A Special")
    doc = Document(f"<header>Summer sale</header>{changed}<footer>Latest updates</footer>", URL)
    result = inspect_page(doc, SCHEMA, CONFIG.field_formats, ".product", original)
    assert result.profile is not None
    assert result.profile.structure == original.structure
    assert result.profile.content != original.content
    assert not eligible_changes(doc, result, SCHEMA, CONFIG, [original]).eligible
    assert "Laptop" not in str(result.profile.model_dump())


@pytest.mark.parametrize(
    "html",
    [
        "<title>Access Denied</title><article class='product'>Restricted</article>",
        "<form><input type='password'></form>",
        "<h1>Verify that you are human to continue</h1>",
        "<form id='challenge-form'><p>Checking browser</p></form>",
    ],
)
def test_access_challenges_are_ineligible(html: str) -> None:
    with pytest.raises(InspectionError, match="access_restriction"):
        Document(html, URL)


@pytest.mark.parametrize(
    ("error", "category"),
    [
        ("RobotsDeniedError", "robots_denied"),
        ("UnsafeUrlError", "destination_rejected"),
        ("HTTPStatusError: 429", "access_restriction"),
        ("HTTPStatusError: 404", "http_not_found"),
        ("ReadTimeout", "network_timeout"),
        ("ConnectError", "network_connect_error"),
        ("HTTPStatusError: 500", "http_server_error"),
    ],
)
def test_network_and_policy_failures_have_separate_categories(error: str, category: str) -> None:
    assert network_category({URL: error}) == category


def test_semantic_lookalikes_and_global_price_do_not_validate() -> None:
    case = next(case for case in DATA["cases"] if case["name"] == "D_ambiguous")
    doc = Document(case["html"], URL)
    for wrong in (".original-price", ".shipping-price", "aside .price"):
        with pytest.raises(InspectionError):
            validate_plan(
                SelectorPlan(
                    container=".product",
                    fields=[
                        CandidateField(
                            field="current_price",
                            selector=wrong,
                            kind=SelectorKind.CSS,
                        )
                    ],
                ),
                SCHEMA,
                CONFIG,
                [doc],
                [profile()],
            )
    with pytest.raises(InspectionError):
        validate_plan(
            SelectorPlan(
                container=None,
                fields=[
                    CandidateField(
                        field="current_price",
                        selector=".current-price",
                        kind=SelectorKind.CSS,
                    )
                ],
            ),
            SCHEMA,
            CONFIG,
            [doc],
            [profile()],
        )


def test_xpath_uses_record_relative_roots_and_rejects_functions() -> None:
    doc = Document(DATA["reference"], URL)
    safe = CandidateField(
        field="current_price", kind=SelectorKind.XPATH, selector="//span[@class='product-price']"
    )
    assert candidate_safe(safe)
    assert not candidate_safe(safe.model_copy(update={"selector": "count(//span)"}))
    validated = validate_plan(
        SelectorPlan(container=".product", fields=[safe]), SCHEMA, CONFIG, [doc], [profile()]
    )
    rows = inspect_page(doc, validated.schema, CONFIG.field_formats, ".product").records
    assert [row["current_price"] for row in rows] == ["799", "899"]


@pytest.mark.parametrize(
    ("field", "markup"),
    [
        ("title", "<h2 class='category-title'>Cameras</h2>"),
        ("availability", "<span class='shipping-stock'>In stock</span>"),
        ("rating", "<span class='review-count'>5</span>"),
        ("product_url", "<aside><a href='/ad' class='product-link'>Product</a></aside>"),
    ],
)
def test_lookalike_roles_cannot_supply_contextual_identity(field: str, markup: str) -> None:
    scope = Document(markup, URL).scopes(None)[0]
    node = scope.root.select_one("h2, span, a")
    assert node is not None
    assert field_context(ExtractionField(name=field, selector="x"), node, None) == 0
