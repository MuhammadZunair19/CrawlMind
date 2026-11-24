# Phase 1 architecture and risk record

## Module boundaries

```mermaid
classDiagram
  class Scraper {
    <<Protocol>>
    +scrape(ScrapeRequest) ScrapeResult
  }
  class HttpScraper
  class BrowserScraper
  class AutomaticScraper
  class UrlSafetyPolicy
  class Crawler
  Scraper <|.. HttpScraper
  Scraper <|.. BrowserScraper
  AutomaticScraper --> HttpScraper
  AutomaticScraper --> BrowserScraper
  HttpScraper --> UrlSafetyPolicy
  BrowserScraper --> UrlSafetyPolicy
  Crawler --> Scraper
```

`models.py` is the stable boundary. Fetchers own network/browser lifecycle; `extraction.py` remains deterministic and side-effect free; `security.py` owns destination decisions; the crawler composes a scraper without bypassing it.

## Key decisions

1. **HTTP first.** Automatic mode attempts a bounded HTTP request and uses a browser only when extraction fails or known client-rendering shell signals are present. Explicit modes remain available.
2. **Manual redirects.** HTTPX automatic redirects are disabled so every destination receives URL, allowlist, DNS, robots, and rate checks.
3. **All-address DNS validation.** Mixed public/private DNS answers are denied. Literal addresses use the same classification. Metadata hostnames and non-global ranges are denied independently.
4. **Isolated fixture policy.** Local integration tests require loopback. They receive a policy from `for_tests()`; production configuration cannot toggle that private field.
5. **Conservative robots failure.** Network/server uncertainty denies. A clear non-auth 4xx means the origin publishes no rules.
6. **Bounded traversal.** Pagination is breadth-first, normalized, de-duplicated, and constrained by page count, depth, and optionally registrable host equality (Phase 1 uses exact hostname equality).
7. **No premature persistence.** Phase 1 results are in-memory typed objects. Database schemas and ownership enforcement begin together in Phase 2.

## Threat model

Untrusted inputs include URLs, DNS answers, redirects, headers, response bytes, DOM content, selectors, scripts, and subresource URLs. Controls prevent access to private infrastructure, metadata services, unsupported protocols, downloads, unbounded bodies/traversal, and silent extraction failures. HTML evidence is retained as text only and must be sanitized before a future UI renders it.

## Residual risks and future hardening

- DNS can change between validation and the underlying socket connection. Run scraping workers with egress filtering. Evaluate an HTTPX network backend that connects only to a validated address while preserving Host/SNI before multi-tenant deployment.
- Playwright validates requests through routing and validates final navigation, but the browser is a separate network process. Container/network egress policy remains necessary.
- Browser HTML size is checked after navigation. Add response streaming/interception limits and browser process memory/CPU quotas before accepting arbitrary tenant workloads.
- Exact-host same-domain crawling is intentionally conservative. A future opt-in eTLD+1 mode should use the Public Suffix List.
- Selector complexity can consume CPU in parsers. Execution-level CPU/memory quotas belong to worker isolation in Phase 3.

