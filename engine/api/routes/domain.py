"""POST /v1/domain — what is known about a domain, not a page.

Every other endpoint reads a page. This one reads the things a page cannot
tell you: how old the domain is, who registered it, where it is hosted, and
who links to it. Off-page signals like these often explain a ranking that
on-page work cannot, and the first of them is one RDAP call away.

Nothing here touches the target's web server, so nothing here can be blocked,
rate-limited or fingerprinted, and no proxy is involved. It is priced as one
flat unit for that reason rather than as a fetch.

Backlinks come from OUR OWN crawl graph — every page SnoopScan has ever
fetched, folded down to domain -> domain. That is honest about what it is: it
answers "who, that we have seen, links to this", not "every link on the web".
The response says so in `backlinks.source` rather than leaving a caller to
assume a web-scale index.

The buyer's report built on these facts (POST /v1/domain/report and
/v1/domain/history/snapshots) is withheld from the open core and lives in
engine/api/routes/domain_report.py, on the hosted service only.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter

from engine.api import billing
from engine.api.deps import ApiKeyDep
from engine.core import domain_intel
from engine.core.models import Cost, DomainRequest
from engine.storage import repositories as repo

router = APIRouter(tags=["domain"])


@router.post("/domain")
async def domain_intelligence(body: DomainRequest, key: ApiKeyDep) -> dict[str, Any]:
    billing.assert_credits(key)

    host = domain_intel.normalise(body.domain)

    lookup, dns, links = await asyncio.gather(
        domain_intel.lookup_registration(host) if body.registration else _none(),
        domain_intel.dns_records(host) if body.dns else _none(),
        _backlinks(host, body.backlinkLimit) if body.backlinks else _none(),
    )

    cost = Cost(extras={"domain": 1})
    await billing.charge(key, endpoint="domain", url=host, cost=cost)

    data: dict[str, Any] = {"domain": host, "cost": cost.model_dump()}
    # `evidence` says, per lookup, whether it ANSWERED. It sits beside the old
    # keys rather than in place of them: the SDKs and the MCP tool read
    # `registration` and `dns` as they were.
    evidence: dict[str, Any] = {}
    if lookup is not None:
        evidence["registration"] = lookup.evidence.as_dict()
        data["registration"] = vars(lookup.record) if lookup.record is not None else None
        if lookup.record is None:
            data.setdefault("warnings", []).append(registration_warning(lookup.evidence))
    if dns is not None:
        data["dns"] = vars(dns)
        evidence["dns"] = {
            "status": dns.status,
            "reason": dns.reason,
            "source": "dns",
            "checkedAt": dns.checkedAt,
        }
        unanswered = [
            record
            for record, state in dns.recordStatus.items()
            if state.get("status") not in domain_intel.ANSWERED
        ]
        if unanswered:
            data.setdefault("warnings", []).append(
                f"dns: the {', '.join(unanswered)} lookup did not complete, so an empty list "
                "there means unknown, not absent. See dns.recordStatus."
            )
    if evidence:
        data["evidence"] = evidence
    if lookup is not None:
        # Built from the two answers above; no extra request. Never says
        # "available" without "likely" (see domain_intel.availability).
        data["availability"] = domain_intel.availability(lookup, dns)
    if links is not None:
        data["backlinks"] = links

    return {"success": True, "data": data}


def registration_warning(evidence: domain_intel.Evidence) -> str:
    """The one line a caller reads when there is no registration record.

    It used to say "may be unregistered" for every cause, including a registry
    that simply timed out — a reassurance nobody had evidence for. Now it
    names the state, and only `absent` mentions availability.
    """
    reason = evidence.reason or ""
    if evidence.status == "absent":
        return (
            "registration: the registry has no record of this domain. It may be "
            f"unregistered; confirm with a registrar. {reason}"
        ).strip()
    return f"registration: unknown ({evidence.status}). {reason}".strip()


async def _none() -> None:
    return None


async def _backlinks(host: str, limit: int) -> dict[str, Any]:
    referring, seen = await repo.backlink_totals(host)
    out_domains, out_links = await repo.outbound_totals(host)
    rows = await repo.backlinks(host, limit=limit) if referring else []

    return {
        # Named, not implied. This is what SnoopScan has crawled, which is not
        # the web — a caller comparing it against a backlink vendor's number
        # deserves to know why they differ.
        "source": "snoopscan-crawl",
        "referringDomains": referring,
        "linksSeen": seen,
        "outboundDomains": out_domains,
        "outboundLinks": out_links,
        "referrers": [
            {
                "domain": r["source_domain"],
                "links": r["links"],
                "sampleFrom": r["sample_source_url"],
                "sampleTo": r["sample_target_url"],
                "firstSeen": r["first_seen"].isoformat() if r["first_seen"] else None,
                "lastSeen": r["last_seen"].isoformat() if r["last_seen"] else None,
            }
            for r in rows
        ],
    }
