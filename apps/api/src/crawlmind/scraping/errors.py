"""Typed scraping failures suitable for API and worker boundaries."""


class ScrapingError(Exception):
    """Base class for expected scraping failures."""


class UnsafeUrlError(ScrapingError):
    """The destination violates outbound network policy."""


class RobotsDeniedError(ScrapingError):
    """robots.txt disallows the requested path."""


class ResponseTooLargeError(ScrapingError):
    """A response exceeded its configured byte limit."""


class ExtractionValidationError(ScrapingError):
    """Extracted data does not satisfy its schema."""


class BrowserUnavailableError(ScrapingError):
    """A browser scrape was requested but Chromium is unavailable."""
