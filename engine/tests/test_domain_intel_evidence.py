"""What the registry and DNS answered, as evidence states. Public: domain_intel.

The rule every test here circles: missing evidence is not good news. A
registry that timed out must not read as "may be unregistered", and a DNS
failure must not read as "no MX record".

These exercise only the public `/v1/domain` lookups, so they ship with the
open core. No live network; the RDAP bootstrap is a
trimmed capture in fixtures/rdap/.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import dns.exception
import dns.resolver
import httpx
import pytest

from engine.core import domain_intel
from engine.core.domain_intel import (
    Evidence,
    classify_rdap_status,
    dns_records,
    lookup_registration,
)

FIXTURES = Path(__file__).parent / "fixtures" / "rdap"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# -- evidence states: RDAP ---------------------------------------------------


@pytest.mark.parametrize(
    ("code", "supported", "status"),
    [
        (200, True, "found"),
        (404, True, "absent"),
        (404, False, "unsupported"),
        (404, None, "absent"),
        (403, True, "blocked"),
        (429, True, "blocked"),
        (504, True, "timed_out"),
        (500, True, "error"),
    ],
)
def test_every_rdap_status_maps_to_one_evidence_state(
    code: int, supported: bool | None, status: str
) -> None:
    verdict = classify_rdap_status(code, tld_supported=supported)
    assert verdict.status == status
    if status != "found":
        assert verdict.reason, "a state other than found always says why"


def test_a_404_without_the_bootstrap_list_says_it_could_not_rule_out_no_rdap() -> None:
    reason = classify_rdap_status(404, tld_supported=None).reason or ""
    assert "could not be read" in reason


def _rdap_client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _fresh_bootstrap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(domain_intel, "_bootstrap", None)


BOOTSTRAP = json.loads(fixture("rdap_bootstrap_excerpt.json"))
RDAP_RECORD = {
    "events": [
        {"eventAction": "registration", "eventDate": "2011-03-02T10:00:00Z"},
        {"eventAction": "expiration", "eventDate": "2027-03-02T10:00:00Z"},
    ],
    "status": ["client transfer prohibited"],
}


def _handler(rdap: Any) -> Any:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.host == "data.iana.org":
            return httpx.Response(200, json=BOOTSTRAP)
        return rdap(request)

    handle.calls = calls  # type: ignore[attr-defined]
    return handle


async def test_a_tld_with_no_rdap_service_is_unsupported_and_never_asked() -> None:
    handler = _handler(lambda r: httpx.Response(404))
    async with _rdap_client(handler) as client:
        out = await lookup_registration("example.zz", client)
    assert out.evidence.status == "unsupported"
    assert out.record is None
    assert all("data.iana.org" in u for u in handler.calls), "no RDAP request for an unknown TLD"


async def test_a_registry_404_on_a_supported_tld_is_absent() -> None:
    async with _rdap_client(_handler(lambda r: httpx.Response(404))) as client:
        out = await lookup_registration("surely-not-registered-xq.info", client)
    assert out.evidence.status == "absent"


async def test_a_registry_timeout_is_timed_out_not_absent() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    async with _rdap_client(_handler(slow)) as client:
        out = await lookup_registration("bestvpnprovider.info", client)
    assert out.evidence.status == "timed_out"
    assert out.record is None


async def test_a_rate_limited_registry_is_blocked() -> None:
    async with _rdap_client(_handler(lambda r: httpx.Response(429))) as client:
        out = await lookup_registration("bestvpnprovider.info", client)
    assert out.evidence.status == "blocked"


async def test_an_unreadable_registry_answer_is_an_error() -> None:
    async with _rdap_client(_handler(lambda r: httpx.Response(200, text="<html>"))) as client:
        out = await lookup_registration("bestvpnprovider.info", client)
    assert out.evidence.status == "error"


async def test_a_readable_record_is_found() -> None:
    async with _rdap_client(_handler(lambda r: httpx.Response(200, json=RDAP_RECORD))) as client:
        out = await lookup_registration("bestvpnprovider.info", client)
    assert out.evidence.status == "found"
    assert out.record is not None and out.record.createdAt.startswith("2011")


def test_the_old_warning_no_longer_calls_a_timeout_unregistered() -> None:
    """The core fault: every missing record read as 'may be
    unregistered', including a registry that simply did not answer."""
    from engine.api.routes.domain import registration_warning

    for status in ("timed_out", "blocked", "error", "unsupported"):
        text = registration_warning(Evidence(status, "why", "rdap"))  # type: ignore[arg-type]
        assert "unregistered" not in text
        assert status in text
    assert "unregistered" in registration_warning(Evidence("absent", "no record", "rdap"))


# -- evidence states: DNS ----------------------------------------------------


class _Answer:
    def __init__(self, text: str) -> None:
        self.text = text

    def to_text(self) -> str:
        return self.text


class FakeResolver:
    def __init__(self, table: dict[str, Any]) -> None:
        self.table = table

    async def resolve(self, qname: str, rdtype: str) -> Any:
        value = self.table.get(rdtype, dns.resolver.NoAnswer())
        if isinstance(value, BaseException):
            raise value
        return [_Answer(v) for v in value]


async def test_nxdomain_settles_every_record_type_as_absent() -> None:
    resolver = FakeResolver(
        {t: dns.resolver.NXDOMAIN() for t in ("A", "AAAA", "MX", "NS")}
        | {"TXT": dns.exception.Timeout()}
    )
    out = await dns_records("gone-domain.info", resolver=resolver)
    assert out.status == "absent"
    assert {v["status"] for v in out.recordStatus.values()} == {"absent"}


async def test_no_answer_is_absent_for_that_type_only() -> None:
    resolver = FakeResolver({"A": ["93.184.216.34"], "NS": ["a.iana-servers.net."]})
    out = await dns_records("example.com", resolver=resolver)
    assert out.status == "found"
    assert out.recordStatus["A"]["status"] == "found"
    assert out.recordStatus["MX"]["status"] == "absent"
    assert out.mx == []


async def test_a_dns_timeout_is_not_a_missing_mx_record() -> None:
    """The empty list is the same either way. The status is what differs."""
    resolver = FakeResolver({"A": ["1.2.3.4"], "MX": dns.exception.Timeout()})
    out = await dns_records("example.com", resolver=resolver)
    assert out.mx == []
    assert out.recordStatus["MX"]["status"] == "timed_out"


async def test_servfail_is_an_error_for_that_type() -> None:
    resolver = FakeResolver({"A": ["1.2.3.4"], "MX": dns.resolver.NoNameservers()})
    out = await dns_records("example.com", resolver=resolver)
    assert out.recordStatus["MX"]["status"] == "error"


async def test_dmarc_is_read_from_its_own_name() -> None:
    resolver = FakeResolver({"TXT": ["v=DMARC1; p=reject"]})
    status, value = await domain_intel.dmarc_record("example.com", resolver=resolver)
    assert (status, value) == ("found", "v=DMARC1; p=reject")
    status, _ = await domain_intel.dmarc_record("example.com", resolver=FakeResolver({}))
    assert status == "absent"


def test_a_cdn_edge_address_is_recognised_as_the_edge() -> None:
    assert domain_intel.cdn_for(["104.21.33.10"]) == "Cloudflare"
    assert domain_intel.cdn_for(["93.184.216.34"]) is None
