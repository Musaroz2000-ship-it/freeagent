"""URL policy for the sandbox browser."""

from __future__ import annotations

import pytest

from freeagent.browser.policy import (
    BrowserBlocked,
    UrlPolicy,
    blocked_address,
    legacy_ipv4,
)


def resolver(host: str) -> list[str]:
    return {
        "example.com": ["93.184.216.34"],
        "public.test": ["2606:2800:220:1:248:1893:25c8:1946"],
        "private.test": ["10.0.0.5"],
        "metadata.test": ["169.254.169.254"],
    }.get(host, [])


@pytest.fixture()
def policy() -> UrlPolicy:
    return UrlPolicy(resolver=resolver)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "https://example.com/docs/page?q=1#top",
        "http://example.com:8080/",
        "https://public.test/",
        "https://93.184.216.34/",
    ],
)
def test_public_urls_are_allowed(policy: UrlPolicy, url: str) -> None:
    decision = policy.check(url)
    assert decision.allowed, decision.reason


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://localhost/", "localhost"),
        ("http://LOCALHOST:8080/", "localhost"),
        ("http://localhost./", "localhost"),
        ("http://api.localhost/", "localhost"),
        ("http://127.0.0.1/", "loopback"),
        ("http://127.1.2.3/", "loopback"),
        ("http://[::1]/", "loopback"),
        ("http://[::ffff:127.0.0.1]/", "loopback"),
        ("http://10.0.0.1/", "private"),
        ("http://172.16.5.4/", "private"),
        ("http://192.168.0.10/", "private"),
        ("http://100.64.0.1/", "non-public"),
        ("http://169.254.169.254/latest/meta-data/", "metadata"),
        ("http://100.100.100.200/", "metadata"),
        ("http://192.0.0.192/", "metadata"),
        ("http://metadata.google.internal/", "blocked"),
        ("http://instance-data/", "blocked"),
        ("http://kubernetes.default.svc/", "blocked"),
        ("http://private.test/", "private"),
        ("http://metadata.test/", "metadata"),
        ("file:///etc/passwd", "scheme"),
        ("javascript:alert(1)", "scheme"),
        ("data:text/html,hi", "scheme"),
        ("http://user:pass@example.com/", "credentials"),
        ("http://example.com@127.0.0.1/", "credentials"),
        ("", "empty"),
    ],
)
def test_dangerous_urls_are_blocked(policy: UrlPolicy, url: str, reason: str) -> None:
    decision = policy.check(url)
    assert not decision.allowed
    assert reason in decision.reason


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://2130706433/", "127.0.0.1"),
        ("http://0x7f000001/", "127.0.0.1"),
        ("http://017700000001/", "127.0.0.1"),
        ("http://0x7f.1/", "127.0.0.1"),
        ("http://127.0.1/", "127.0.0.1"),
    ],
)
def test_legacy_numeric_hosts_are_decoded(policy: UrlPolicy, url: str, expected: str) -> None:
    decision = policy.check(url)
    assert not decision.allowed
    assert expected in decision.reason


def test_legacy_ipv4_matches_inet_aton() -> None:
    assert str(legacy_ipv4("2130706433")) == "127.0.0.1"
    assert str(legacy_ipv4("0x7f.1")) == "127.0.0.1"
    assert legacy_ipv4("example.com") is None
    assert legacy_ipv4("1.2.3.4.5") is None
    assert legacy_ipv4("256.1.1.1") is None


@pytest.mark.parametrize(
    "address",
    ["169.254.169.254", "fd00:ec2::254", "::1", "fe80::1", "10.1.1.1", "0.0.0.0"],
)
def test_metadata_and_local_addresses_are_reported(address: str) -> None:
    assert blocked_address(address)


@pytest.mark.parametrize("address", ["93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"])
def test_public_addresses_pass(address: str) -> None:
    assert blocked_address(address) is None


def test_check_or_raise_carries_the_reason(policy: UrlPolicy) -> None:
    with pytest.raises(BrowserBlocked) as excinfo:
        policy.check_or_raise("http://169.254.169.254/")
    assert "metadata" in excinfo.value.reason


def test_overlong_url_is_blocked(policy: UrlPolicy) -> None:
    assert not policy.check("https://example.com/" + "a" * 5000).allowed
