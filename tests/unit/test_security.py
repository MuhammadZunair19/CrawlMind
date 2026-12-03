import pytest

from crawlmind.scraping.errors import UnsafeUrlError
from crawlmind.scraping.security import UrlSafetyPolicy, normalize_url


async def public_resolver(_host: str, _port: int) -> set[str]:
    return {"93.184.216.34"}


async def private_resolver(_host: str, _port: int) -> set[str]:
    return {"10.0.0.1", "93.184.216.34"}


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/file",
        "file:///etc/passwd",
        "http://user:password@example.com/",
        "http://127.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://metadata.google.internal/",
        "http://224.0.0.1/",
        "http://[ff02::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://example.com:0/",
        "http://example.com:65536/",
    ],
)
async def test_rejects_unsafe_url_forms(url: str) -> None:
    with pytest.raises(UnsafeUrlError):
        await UrlSafetyPolicy(resolver=public_resolver).validate(url)


async def test_rejects_entire_dns_answer_if_one_address_is_private() -> None:
    with pytest.raises(UnsafeUrlError, match="non-public"):
        await UrlSafetyPolicy(resolver=private_resolver).validate("https://example.com/")


async def test_allowlist_accepts_exact_host_and_subdomain() -> None:
    policy = UrlSafetyPolicy(allowed_hosts=frozenset({"example.com"}), resolver=public_resolver)

    assert (await policy.validate("https://www.example.com/path")).host == "www.example.com"
    with pytest.raises(UnsafeUrlError, match="allowlist"):
        await policy.validate("https://example.net/")


async def test_redirect_credentials_are_rejected_before_normalization() -> None:
    policy = UrlSafetyPolicy(resolver=public_resolver)

    with pytest.raises(UnsafeUrlError, match="credentials"):
        await policy.validate("//user:secret@example.com/path", base_url="https://example.com/")


def test_normalization_removes_fragment_and_default_port() -> None:
    assert normalize_url("HTTPS://Example.COM:443/a/../b?q=1#fragment") == (
        "https://example.com/a/../b?q=1"
    )
