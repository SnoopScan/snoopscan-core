"""What is known about a DOMAIN, as opposed to a page.

SnoopScan reads pages, but some questions are about the domain underneath
one — how old it is, who runs it, who links to it. Off-page signals such as
domain age often explain a ranking gap that no amount of on-page work
answers, and RDAP shows them in one request.

Two free sources, no key and no vendor between us and the answer:

    RDAP    the protocol that replaced WHOIS. JSON over HTTPS, one request,
            gives registration and expiry dates, the registrar and the
            nameservers. Domain AGE is a subtraction.
    DNS     A/AAAA/MX/NS/TXT, which is where hosting, mail provider and CDN
            come from.

Both are deliberately separate from the fetch ladder: neither touches the
target's web server, so neither can be blocked, rate-limited or fingerprinted,
and neither needs a proxy.

EVIDENCE STATES. A lookup must never collapse "we could not find out" into
"there is nothing": an RDAP timeout read as None would tell the caller the
domain "may be unregistered", and a DNS timeout read as [] is
indistinguishable from "this domain has no MX record". Someone buying a
domain on that answer is making a decision on a network blip. So every
lookup carries one of seven states, with a reason:

    found         the source answered and the thing exists
    absent        the source answered, authoritatively, that it does not
    unsupported   there is no source to ask (a TLD that publishes no RDAP)
    blocked       the source refused us (403, 429)
    timed_out     the source did not answer in time
    error         the source answered with something we cannot use
    not_checked   nobody asked (the caller turned the lookup off)

Only `found` and `absent` are evidence. The other five are the ABSENCE of
evidence, and no wording downstream may read them as reassurance.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import httpx
import structlog

from engine.core.errors import InvalidRequest
from engine.settings import settings

logger = structlog.get_logger(__name__)

# A hostname, and nothing that could climb out of the URL path we put it in.
# RDAP takes the domain as a path segment, so this is a boundary, not a
# nicety: `../` or a scheme here would address a different endpoint entirely.
_HOSTNAME = re.compile(r"^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?:\.(?!-)[a-z0-9-]{1,63})+$")

# The registrar's own dates, in the order RDAP names them.
_REGISTERED = ("registration", "reregistration")
_EXPIRES = ("expiration",)
_UPDATED = ("last changed", "last update of RDAP database")

RECORD_TYPES = ("A", "AAAA", "MX", "NS", "TXT")

Status = Literal["found", "absent", "unsupported", "blocked", "timed_out", "error", "not_checked"]
STATUSES: tuple[Status, ...] = (
    "found",
    "absent",
    "unsupported",
    "blocked",
    "timed_out",
    "error",
    "not_checked",
)
# The two states that are an ANSWER. Everything else means "we do not know".
ANSWERED: frozenset[str] = frozenset({"found", "absent"})

# IANA's bootstrap registry: which TLDs publish RDAP, and where. rdap.org
# forwards on the same file, but answers a TLD it has no server for with the
# same 404 it uses for "no such domain" — so the only way to tell "this TLD
# has no RDAP" from "this domain is not registered" is to read the list
# ourselves before asking.
BOOTSTRAP_URL = "https://data.iana.org/rdap/dns.json"
_BOOTSTRAP_TTL_S = 24 * 3600
_bootstrap: tuple[float, frozenset[str]] | None = None
# TLD -> that registry's own RDAP base URL, from the same file. The bulk
# screen asks each registry directly, so its pacing is per registry and one
# redirector's rate limit is not shared by every TLD at once.
_services: dict[str, str] | None = None


def now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


@dataclass(frozen=True)
class Evidence:
    """One source's answer, with the state it came back in and why.

    `reason` is plain words a buyer can read. It is always set for anything
    other than `found`, because a state with no reason is the silent null this
    type exists to replace.
    """

    status: Status
    reason: str | None = None
    source: str | None = None
    checkedAt: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "source": self.source,
            "checkedAt": self.checkedAt,
        }


def not_checked(source: str, reason: str = "Not requested.") -> Evidence:
    return Evidence("not_checked", reason, source, None)


@dataclass(frozen=True)
class Registration:
    createdAt: str | None = None
    expiresAt: str | None = None
    updatedAt: str | None = None
    # The number an SEO question is actually asking. Derived, not reported:
    # every caller was going to subtract these two dates themselves.
    ageDays: int | None = None
    registrar: str | None = None
    nameservers: list[str] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RegistrationLookup:
    """RDAP's answer and the state it came back in. `record` is set only when
    the state is `found`.

    `authoritative` is True for an `absent` answer only when the TLD is KNOWN
    to publish RDAP (it is on IANA's bootstrap list), so the 404 came from the
    registry's own service. When the list could not be read, a 404 may only
    mean nobody had a server to send us to, and that is not "no record".
    """

    evidence: Evidence
    record: Registration | None = None
    authoritative: bool = False


@dataclass(frozen=True)
class Dns:
    a: list[str] = field(default_factory=list)
    aaaa: list[str] = field(default_factory=list)
    mx: list[str] = field(default_factory=list)
    ns: list[str] = field(default_factory=list)
    txt: list[str] = field(default_factory=list)
    # Beside the lists above: an empty `mx` alone means either "no MX record"
    # or "the resolver timed out" and nobody can tell which;
    # `recordStatus["MX"]` says. `status` is the whole name's state:
    # `absent` there is NXDOMAIN, the name does not exist in DNS at all.
    status: Status = "not_checked"
    reason: str | None = None
    recordStatus: dict[str, dict[str, str | None]] = field(default_factory=dict)
    checkedAt: str | None = None


def normalise(value: str) -> str:
    """A bare registrable hostname from a URL, a host, or something wrong.

    Callers pass all three — `https://example.com/path`, `www.example.com`,
    `example.com` — and a domain endpoint that only accepted one of them would
    be answering a question nobody asked.
    """
    from engine.core.urls import registrable_domain

    candidate = (value or "").strip().lower()
    if not candidate:
        raise InvalidRequest("A domain or URL is required.")
    candidate = registrable_domain(candidate) or candidate
    candidate = candidate.split("/")[0].split("@")[-1].split(":")[0].strip(".")

    if not _HOSTNAME.match(candidate):
        raise InvalidRequest(f"{value!r} is not a domain. Pass a hostname or an absolute URL.")
    return candidate


def _vcard_name(entity: dict[str, Any]) -> str | None:
    """The `fn` field out of RDAP's jCard, which is an array of arrays."""
    vcard = entity.get("vcardArray")
    if not isinstance(vcard, list) or len(vcard) < 2:
        return None
    for item in vcard[1]:
        if isinstance(item, list) and len(item) >= 4 and item[0] == "fn":
            return str(item[3]) or None
    return None


def _event(events: list[dict[str, Any]], names: tuple[str, ...]) -> str | None:
    for name in names:
        for event in events:
            if str(event.get("eventAction", "")).lower() == name:
                date = event.get("eventDate")
                if date:
                    return str(date)
    return None


def _age_days(created: str | None) -> int | None:
    if not created:
        return None
    try:
        when = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0, (datetime.now(UTC) - when).days)


def parse_rdap(payload: dict[str, Any]) -> Registration:
    """RDAP's own shape into ours. Pure, so it can be tested off a capture."""
    events = [e for e in (payload.get("events") or []) if isinstance(e, dict)]
    created = _event(events, _REGISTERED)

    registrar = None
    for entity in payload.get("entities") or []:
        if isinstance(entity, dict) and "registrar" in (entity.get("roles") or []):
            registrar = _vcard_name(entity)
            break

    nameservers = sorted(
        {
            str(ns.get("ldhName", "")).lower()
            for ns in (payload.get("nameservers") or [])
            if isinstance(ns, dict) and ns.get("ldhName")
        }
    )

    return Registration(
        createdAt=created,
        expiresAt=_event(events, _EXPIRES),
        updatedAt=_event(events, _UPDATED),
        ageDays=_age_days(created),
        registrar=registrar,
        nameservers=nameservers,
        statuses=[str(s) for s in (payload.get("status") or [])],
    )


def parse_bootstrap(payload: dict[str, Any]) -> frozenset[str]:
    """The TLDs IANA's bootstrap file says publish RDAP. Pure.

    The file is `{"services": [[["com", "net"], ["https://..."]], ...]}`: each
    service is a list of TLDs and a list of base URLs.
    """
    tlds: set[str] = set()
    for service in payload.get("services") or []:
        if isinstance(service, list) and service and isinstance(service[0], list):
            tlds.update(str(t).lower().strip(".") for t in service[0])
    return frozenset(tlds)


def parse_bootstrap_services(payload: dict[str, Any]) -> dict[str, str]:
    """TLD -> the first HTTPS base URL IANA lists for it. Pure."""
    out: dict[str, str] = {}
    for service in payload.get("services") or []:
        if not (isinstance(service, list) and len(service) >= 2):
            continue
        tlds, urls = service[0], service[1]
        if not (isinstance(tlds, list) and isinstance(urls, list)):
            continue
        base = next((str(u) for u in urls if str(u).startswith("https://")), None)
        base = base or next((str(u) for u in urls), None)
        if base is None:
            continue
        for tld in tlds:
            out[str(tld).lower().strip(".")] = base.rstrip("/")
    return out


def tld_of(host: str) -> str:
    return host.rsplit(".", 1)[-1]


def classify_rdap_status(code: int, *, tld_supported: bool | None) -> Evidence:
    """What an RDAP HTTP status means, before the body is read. Pure.

    404 is only `absent` when the TLD is known to publish RDAP; otherwise the
    same 404 may just mean the redirector had nowhere to send us.
    """
    src = "rdap"
    if code == 404:
        if tld_supported is False:
            return Evidence("unsupported", "This TLD publishes no RDAP service.", src, now_iso())
        reason = "The registry has no record of this domain."
        if tld_supported is None:
            reason += (
                " The list of TLDs that publish RDAP could not be read, so a missing "
                "RDAP service for this TLD has not been ruled out."
            )
        return Evidence("absent", reason, src, now_iso())
    if code in (403, 429):
        return Evidence(
            "blocked", f"The registry refused the lookup (HTTP {code}).", src, now_iso()
        )
    if code == 408 or code == 504:
        return Evidence("timed_out", f"The registry timed out (HTTP {code}).", src, now_iso())
    if 200 <= code < 300:
        return Evidence("found", None, src, now_iso())
    return Evidence("error", f"The registry answered HTTP {code}.", src, now_iso())


async def _supported_tlds(client: httpx.AsyncClient) -> frozenset[str] | None:
    """IANA's list, cached in-process for a day. None when it cannot be read."""
    global _bootstrap, _services
    if _bootstrap is not None and time.monotonic() - _bootstrap[0] < _BOOTSTRAP_TTL_S:
        return _bootstrap[1]
    try:
        response = await client.get(BOOTSTRAP_URL)
        response.raise_for_status()
        payload = response.json()
        tlds = parse_bootstrap(payload)
        services = parse_bootstrap_services(payload)
    except Exception as exc:  # noqa: BLE001 - the lookup still runs without it
        logger.info("rdap_bootstrap_unavailable", error=str(exc))
        return None
    if tlds:
        _bootstrap = (time.monotonic(), tlds)
        _services = services
    return tlds or None


async def rdap_services(client: httpx.AsyncClient) -> dict[str, str]:
    """TLD -> registry RDAP base URL, read with the bootstrap list. Empty when
    the list cannot be read; callers then fall back to the redirector."""
    await _supported_tlds(client)
    return dict(_services or {})


async def lookup_registration(
    domain: str, client: httpx.AsyncClient | None = None, *, base_url: str | None = None
) -> RegistrationLookup:
    """RDAP for one domain, with the state the answer came back in.

    A TLD missing from IANA's bootstrap list is `unsupported` and no request
    is sent for it. Otherwise one request goes to the configured RDAP base;
    404 is `absent`, 403/429 `blocked`, a timeout `timed_out`, and anything
    else that is not a readable record is `error`. Never raises for a registry
    fault — the DNS half of a report is still worth having.

    `base_url` sends the request to one registry's own RDAP service instead
    of the configured redirector (the bulk screen does this).
    """
    host = normalise(domain)
    owns = client is None
    client = client or httpx.AsyncClient(
        timeout=httpx.Timeout(15.0),
        follow_redirects=True,
        headers={"User-Agent": settings.user_agent},
    )
    src = "rdap"
    try:
        tlds = await _supported_tlds(client)
        supported = None if tlds is None else tld_of(host) in tlds
        if supported is False:
            return RegistrationLookup(
                Evidence(
                    "unsupported",
                    f"The .{tld_of(host)} registry publishes no RDAP service, so "
                    "registration dates could not be read from RDAP.",
                    src,
                    now_iso(),
                )
            )
        try:
            response = await client.get(
                f"{(base_url or settings.rdap_base_url).rstrip('/')}/domain/{host}",
                headers={"Accept": "application/rdap+json"},
            )
        except httpx.TimeoutException:
            return RegistrationLookup(
                Evidence("timed_out", "The registry did not answer in time.", src, now_iso())
            )
        except httpx.HTTPError as exc:
            return RegistrationLookup(
                Evidence(
                    "error",
                    f"The registry could not be reached ({type(exc).__name__}).",
                    src,
                    now_iso(),
                )
            )
        verdict = classify_rdap_status(response.status_code, tld_supported=supported)
        if verdict.status != "found":
            return RegistrationLookup(
                verdict, authoritative=verdict.status == "absent" and supported is True
            )
        try:
            payload = response.json()
        except ValueError:
            return RegistrationLookup(
                Evidence("error", "The registry's answer was not readable JSON.", src, now_iso())
            )
        if not isinstance(payload, dict):
            return RegistrationLookup(
                Evidence("error", "The registry's answer was not an RDAP record.", src, now_iso())
            )
        return RegistrationLookup(verdict, parse_rdap(payload))
    finally:
        if owns:
            await client.aclose()


async def registration(domain: str, client: httpx.AsyncClient | None = None) -> Registration | None:
    """The record alone, or None for every state but `found`.

    Kept for callers that only want the dates. Anything that TELLS a person
    about a missing record must use `lookup_registration`, which says why.
    """
    return (await lookup_registration(domain, client)).record


class Resolver(Protocol):
    async def resolve(self, qname: str, rdtype: str) -> Any: ...


def _default_resolver() -> Resolver:
    import dns.asyncresolver

    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = 8.0
    return resolver


def classify_dns_error(exc: BaseException) -> tuple[Status, str, bool]:
    """(state, reason, whole_name) for a resolver exception. Pure.

    `whole_name` is True for NXDOMAIN, which is an answer about the NAME and
    so settles every record type at once.
    """
    import dns.exception
    import dns.resolver

    if isinstance(exc, dns.resolver.NXDOMAIN):
        return "absent", "The name does not exist in DNS (NXDOMAIN).", True
    if isinstance(exc, dns.resolver.NoAnswer):
        return "absent", "The name exists but has no record of this type.", False
    if isinstance(exc, dns.exception.Timeout):
        return "timed_out", "The DNS servers did not answer in time.", False
    if isinstance(exc, dns.resolver.NoNameservers):
        return "error", "Every DNS server refused or failed the query (SERVFAIL).", False
    return "error", f"The DNS lookup failed ({type(exc).__name__}).", False


async def _resolve(resolver: Resolver, name: str, record: str) -> tuple[Status, list[str], str]:
    import dns.exception

    try:
        answer = await resolver.resolve(name, record)
    except dns.exception.DNSException as exc:
        status, reason, _ = classify_dns_error(exc)
        return status, [], reason
    values = sorted({item.to_text().strip('"') for item in answer})
    return "found", values, ""


async def dns_records(
    domain: str, types: tuple[str, ...] = RECORD_TYPES, resolver: Resolver | None = None
) -> Dns:
    """The records that say where a domain lives and who handles its mail.

    Every type is asked for at once. A type that is genuinely missing is an
    empty list with `recordStatus[type] = absent`; one whose lookup failed is
    ALSO an empty list, with `timed_out` or `error` beside it — the list alone
    never tells those apart, which is why the status is there.
    """
    import dns.exception

    host = normalise(domain)
    resolver = resolver or _default_resolver()

    async def one(record: str) -> tuple[str, Status, list[str], str, bool]:
        try:
            answer = await resolver.resolve(host, record)
        except dns.exception.DNSException as exc:
            status, reason, whole = classify_dns_error(exc)
            return record, status, [], reason, whole
        values = sorted({item.to_text().strip('"') for item in answer})
        return record, "found", values, "", False

    results = await asyncio.gather(*(one(t) for t in types))
    checked = now_iso()
    nxdomain = any(whole for *_, whole in results)
    record_status: dict[str, dict[str, str | None]] = {}
    found: dict[str, list[str]] = {}
    for record, status, values, reason, _whole in results:
        if nxdomain and status != "found":
            status, reason = "absent", "The name does not exist in DNS (NXDOMAIN)."
        record_status[record] = {"status": status, "reason": reason or None}
        found[record] = values

    statuses = {v["status"] for v in record_status.values()}
    overall: Status
    overall_reason: str | None
    if nxdomain:
        overall, overall_reason = "absent", "The name does not exist in DNS (NXDOMAIN)."
    elif "found" in statuses:
        overall, overall_reason = "found", None
    elif statuses == {"absent"}:
        overall, overall_reason = "found", "The name exists but has none of these records."
    elif "timed_out" in statuses:
        overall, overall_reason = "timed_out", "The DNS servers did not answer in time."
    else:
        overall, overall_reason = "error", "The DNS lookups failed."
    return Dns(
        a=found.get("A", []),
        aaaa=found.get("AAAA", []),
        mx=found.get("MX", []),
        ns=found.get("NS", []),
        txt=found.get("TXT", []),
        status=overall,
        reason=overall_reason,
        recordStatus=record_status,
        checkedAt=checked,
    )


async def dmarc_record(domain: str, resolver: Resolver | None = None) -> tuple[Status, str | None]:
    """The DMARC policy at `_dmarc.<domain>`, with its state. One extra query."""
    host = normalise(domain)
    resolver = resolver or _default_resolver()
    status, values, reason = await _resolve(resolver, f"_dmarc.{host}", "TXT")
    policy = next((v for v in values if v.lower().startswith("v=dmarc1")), None)
    if status == "found" and policy is None:
        return "absent", None
    return status, policy if status == "found" else (reason or None)


def spf_of(txt: list[str]) -> str | None:
    """The SPF record out of a TXT list, or None. Pure."""
    for value in txt:
        if value.lower().startswith("v=spf1"):
            return value
    return None


# Published edge ranges of the CDNs a parked or redirected domain most often
# sits behind. An A record inside one is the CDN's EDGE, not the origin, so a
# report must never call it "the host". Not exhaustive and not meant to be:
# a miss here means "not recognised", never "not a CDN".
_CDN_RANGES: tuple[tuple[str, str], ...] = (
    ("Cloudflare", "173.245.48.0/20"),
    ("Cloudflare", "103.21.244.0/22"),
    ("Cloudflare", "103.22.200.0/22"),
    ("Cloudflare", "103.31.4.0/22"),
    ("Cloudflare", "141.101.64.0/18"),
    ("Cloudflare", "108.162.192.0/18"),
    ("Cloudflare", "190.93.240.0/20"),
    ("Cloudflare", "188.114.96.0/20"),
    ("Cloudflare", "197.234.240.0/22"),
    ("Cloudflare", "198.41.128.0/17"),
    ("Cloudflare", "162.158.0.0/15"),
    ("Cloudflare", "104.16.0.0/13"),
    ("Cloudflare", "104.24.0.0/14"),
    ("Cloudflare", "172.64.0.0/13"),
    ("Cloudflare", "131.0.72.0/22"),
    ("Fastly", "151.101.0.0/16"),
    ("Fastly", "199.232.0.0/16"),
    ("Vercel", "76.76.21.0/24"),
)
_CDN_NETWORKS = tuple((name, ipaddress.ip_network(cidr)) for name, cidr in _CDN_RANGES)


def cdn_for(addresses: list[str]) -> str | None:
    """The CDN whose edge these addresses belong to, if recognised. Pure.

    Nameservers are deliberately not used: a domain can use a CDN's DNS
    without routing its traffic through that CDN's edge.
    """
    for raw in addresses:
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            continue
        for name, network in _CDN_NETWORKS:
            if ip.version == network.version and ip in network:
                return name
    return None


# -- availability -------------------------------------------------------------
# Built ONLY from evidence already gathered: no extra request, no registrar.
# "Available" is never said without "likely": a registry with no record and a
# name that does not resolve is strong evidence, but a registry can hold a
# name back (reserved, premium, blocked) and only a registrar check shows that
# or the price.

AVAILABILITY_STATUSES = ("likely_available", "registered", "unknown", "no_registry_record")

_REGISTRAR_CAVEAT = (
    "Not confirmed: whether the name is premium or reserved, and what it costs, "
    "needs a check at a registrar."
)
_DROPPING = ("redemption period", "pending delete", "redemptionperiod", "pendingdelete")


def availability(lookup: RegistrationLookup | None, dns: Dns | None) -> dict[str, Any]:
    """Can this name be registered? One status and the reason for it. Pure.

    likely_available    the registry's own RDAP service has no record AND
                        the name does not exist in DNS (NXDOMAIN)
    registered          the registry has a record
    unknown             the registry did not answer, or the evidence
                        conflicts (no record, yet the name resolves)
    no_registry_record  the registry has no record and DNS was NOT
                        checked: a screen, not a finding (the bulk helper
                        runs RDAP only)
    """
    dns_status = dns.status if dns is not None else "not_checked"
    basis = {
        "registration": lookup.evidence.status if lookup is not None else "not_checked",
        "dns": dns_status,
    }

    def out(
        status: str, reason: str, conflict: bool = False, notes: list[str] | None = None
    ) -> dict[str, Any]:
        return {
            "status": status,
            "reason": reason,
            "conflict": conflict,
            "notes": notes or [],
            "basis": basis,
        }

    if lookup is None:
        return out("unknown", "Registration was not checked, so availability is unknown.")
    ev = lookup.evidence
    if ev.status == "found":
        notes: list[str] = []
        statuses = [s.lower() for s in (lookup.record.statuses if lookup.record else [])]
        if any(flag in s for s in statuses for flag in _DROPPING):
            notes.append(
                "The registry shows the name in redemption or pending delete: it may drop. "
                "An expiry date is not a drop date, and a dropping name is often caught by "
                "a backorder before anyone can register it."
            )
        return out(
            "registered", "The registry has a registration record for this domain.", notes=notes
        )
    if ev.status == "absent":
        if not lookup.authoritative:
            return out(
                "unknown",
                "No RDAP record was returned, but it could not be confirmed that this TLD's "
                "registry publishes RDAP, so that is not evidence the name is free. "
                + (ev.reason or ""),
            )
        if dns_status == "absent":
            return out(
                "likely_available",
                "The registry has no record of this domain, and the name does not exist in "
                f"DNS (NXDOMAIN). {_REGISTRAR_CAVEAT}",
            )
        if dns_status == "found":
            return out(
                "unknown",
                "Conflict: the registry has no record of this domain, yet the name resolves "
                "in DNS. The registry answer may be stale or the name held back; check at a "
                "registrar before relying on either.",
                conflict=True,
            )
        if dns_status == "not_checked":
            return out(
                "no_registry_record",
                "The registry has no record of this domain. DNS was not checked, so this is "
                f"a screen, not a finding that the name is likely available. {_REGISTRAR_CAVEAT}",
            )
        return out(
            "unknown",
            f"The registry has no record of this domain, but the DNS check did not answer "
            f"({dns_status}), so the two could not be compared. {_REGISTRAR_CAVEAT}",
        )
    return out(
        "unknown",
        f"Registration could not be checked ({ev.status}). {ev.reason or ''}".strip(),
    )


# -- bulk screen ---------------------------------------------------------------

BULK_MAX = 500


async def screen_registrations(
    names: list[str],
    *,
    per_registry: int = 2,
    max_concurrency: int = 16,
    pause_s: float = 0.25,
    backoff_s: float = 1.0,
    check_dns: bool = False,
    client: httpx.AsyncClient | None = None,
    resolver: Resolver | None = None,
) -> list[dict[str, Any]]:
    """RDAP for up to 500 names, paced per registry. Internal: the operator
    screens auction and drop lists with it.

    Each registry is asked directly (IANA's bootstrap list names its RDAP
    service), at most `per_registry` at a time and `pause_s` apart, so one
    registry's rate limit is never spent on another's names. A registry that
    answers 429 is backed off (the pause rises to `backoff_s`, then doubles,
    up to 8s, and stays raised for the rest of the batch) and the name is
    asked again, twice at most; one that keeps refusing is reported as
    `blocked`, never guessed. RDAP only unless `check_dns`, so an `absent`
    answer reads `no_registry_record` rather than `likely_available`.
    """
    if len(names) > BULK_MAX:
        raise InvalidRequest(f"At most {BULK_MAX} names per request.")
    results: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for raw in names:
        try:
            host = normalise(raw)
        except InvalidRequest as exc:
            key = str(raw)
            if key not in results:
                order.append(key)
                results[key] = {"input": raw, "domain": None, "error": exc.message}
            continue
        if host not in results:
            order.append(host)
            results[host] = {"input": raw, "domain": host}

    owns = client is None
    client = client or httpx.AsyncClient(
        timeout=httpx.Timeout(15.0),
        follow_redirects=True,
        headers={"User-Agent": settings.user_agent},
    )
    try:
        services = await rdap_services(client)
        gates: dict[str, asyncio.Semaphore] = {}
        pauses: dict[str, float] = {}
        last: dict[str, float] = {}
        locks: dict[str, asyncio.Lock] = {}
        overall = asyncio.Semaphore(max_concurrency)

        async def paced(registry: str) -> None:
            async with locks.setdefault(registry, asyncio.Lock()):
                wait = last.get(registry, 0.0) + pauses.get(registry, pause_s) - time.monotonic()
                if wait > 0:
                    await asyncio.sleep(wait)
                last[registry] = time.monotonic()

        async def one(host: str) -> None:
            base = services.get(tld_of(host))
            registry = base or "redirector"
            gate = gates.setdefault(registry, asyncio.Semaphore(per_registry))
            lookup = RegistrationLookup(not_checked("rdap"))
            async with overall, gate:
                for attempt in range(3):
                    await paced(registry)
                    lookup = await lookup_registration(host, client, base_url=base)
                    if lookup.evidence.status != "blocked":
                        break
                    pauses[registry] = min(8.0, max(pauses.get(registry, pause_s) * 2, backoff_s))
                    logger.info("rdap_backoff", registry=registry, attempt=attempt + 1)
            dns = None
            if check_dns and lookup.evidence.status == "absent":
                dns = await dns_records(host, types=("NS",), resolver=resolver)
            rec = lookup.record
            results[host].update(
                {
                    "registry": registry,
                    "registration": lookup.evidence.as_dict(),
                    "availability": availability(lookup, dns),
                    "createdAt": rec.createdAt if rec else None,
                    "expiresAt": rec.expiresAt if rec else None,
                    "registrar": rec.registrar if rec else None,
                    "statuses": rec.statuses if rec else [],
                }
            )

        await asyncio.gather(*(one(h) for h in order if results[h].get("domain")))
    finally:
        if owns:
            await client.aclose()
    return [results[k] for k in order]
