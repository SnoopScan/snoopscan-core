"""POST /v1/leads and GET /v1/leads/{id} — Find Leads. Asynchronous.

Businesses by what they do and where, merged across directories, each with how
to reach it. A run takes minutes, so it is a job: start it, then read it back.
Charged once, at the end, per lead DELIVERED — never per fetch behind it.

Which directories run depends on the country: the caller's `country` (ISO-2),
or the one read from `where`. GET /v1/leads/sources?country=GB lists them, so
a form can say what it will search before it starts. While a run is going, GET
/v1/leads/{id} returns the rows found so far with `partial: true`.

The contract is public; the finding is not. `engine.leads` sits on the
proprietary side of the split, imported at call time, and its absence is a 503
with a reason, the same shape as Places.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import ValidationError

from engine.api import billing
from engine.api.deps import ApiKeyDep
from engine.core import credits as rules
from engine.core.errors import InvalidRequest, JobNotFound, PlacesUnavailable
from engine.core.models import Cost, JobStatus
from engine.storage import repositories as repo
from engine.workers.queue import JobMessage, JobQueue, Queue

router = APIRouter(tags=["leads"])
_queue = JobQueue()

# The notice a source's licence requires wherever its rows are shown or
# exported, by source key. Public on purpose: it is printed to every caller,
# and the text has no value of its own. Overture's is from the licence review
# (CDLA-Permissive-2.0, Apache-2.0 with Foursquare's NOTICE, CC0).
ATTRIBUTION: dict[str, str] = {
    # The short credit, as maps carry it; the full credits and licenses are on
    # the app's Attributions page, which the app links beside this line.
    "overture": "© Overture Maps Foundation and contributors.",
}


def attribution(leads: list[dict[str, Any]]) -> list[str]:
    """The notices these rows need: one per licensed source any of them came from."""
    used = {source for lead in leads for source in (lead.get("sources") or [])}
    return [text for key, text in ATTRIBUTION.items() if key in used]


def _validated(body: dict[str, Any]) -> Any:
    try:
        from engine.leads.models import LeadsRequest
    except ImportError as exc:
        raise PlacesUnavailable() from exc
    try:
        return LeadsRequest.model_validate(body)
    except ValidationError as exc:
        problems = [
            {
                "field": ".".join(str(p) for p in err.get("loc", ())),
                "message": err.get("msg", "invalid"),
                "type": err.get("type", ""),
            }
            for err in exc.errors()
        ]
        raise InvalidRequest("Request failed validation", {"problems": problems}) from exc


async def per_lead_price(contacts: bool, roles: int) -> int:
    """The most one lead can cost: contacts and people are charged only when
    found, so this is a ceiling, and it is what the balance is checked against."""
    extras = {"lead": 1, "lead_contacts": 1 if contacts else 0, "lead_person": roles}
    return rules.credits_for(Cost(extras=extras), await billing.cost_table())


@router.post("/leads")
async def start_leads(body: dict[str, Any], key: ApiKeyDep) -> dict[str, Any]:
    req = _validated(body)
    billing.assert_credits(key)
    # No website, nothing to read: contacts are neither looked for nor charged.
    per_lead = await per_lead_price(req.contacts and req.website != "none", len(req.roles))
    # What the balance covers, as crawl does: lowered and said so, not accepted
    # in full and cut off halfway.
    allowed = await billing.affordable_limit(key, req.limit, per_page=per_lead)

    payload = req.model_dump(mode="json")
    payload["limit"] = allowed
    job_id = await repo.create_job("leads", key.id, payload)
    await repo.set_job_progress(job_id, "queued", allowed, 0)
    await _queue.push(JobMessage(job_id=job_id, kind="leads"), Queue.FETCH_HTTP)
    return {
        "success": True,
        "data": {
            "id": job_id,
            "status": str(JobStatus.QUEUED),
            "limit": allowed,
            "limitRequested": req.limit,
            "creditsPerLeadMax": per_lead,
            "creditsMax": allowed * per_lead,
        },
    }


@router.get("/leads/sources")
async def leads_sources(
    key: ApiKeyDep, country: str | None = None, where: str | None = None
) -> dict[str, Any]:
    """List the sources a Find Leads search covers for a country. Free.

    Pass `country` as a two-letter code (`US`, `GB`), or `where` as a place
    ("Houston, TX"). Returns the country used (null if it could not be
    determined) and, for each source, its `key`, `label` and `countries`
    (a list of codes, or "*" for everywhere).
    """
    _ = key
    try:
        from engine.leads.country import country_name, normalise_country, resolve_country
        from engine.leads.sources import registry
    except ImportError as exc:
        raise PlacesUnavailable() from exc
    code = normalise_country(country) if country else resolve_country(where)
    if country and (code is None or len(code) != 2):
        raise InvalidRequest(
            "country must be a two-letter ISO code, such as US, GB or NG",
            {"problems": [{"field": "country", "message": "not an ISO-2 code"}]},
        )
    return {
        "success": True,
        "data": {
            "country": code,
            "countryName": country_name(code) if code else None,
            "sources": [
                {
                    "key": spec.key,
                    "label": spec.label,
                    "countries": spec.countries if spec.countries == "*" else list(spec.countries),
                }
                for spec in registry.for_country(code)
            ],
        },
    }


@router.get("/leads/{job_id}")
async def leads_status(job_id: str, key: ApiKeyDep) -> dict[str, Any]:
    """Get a Find Leads run: its status, its leads and a summary.

    While `status` is `running`, `partial` is true and `leads` holds the leads
    found so far, without contacts yet. Once `completed`, the leads are final.
    A run stopped with DELETE is `cancelled` and keeps the leads it had,
    charged as usual. `summary.attribution` lists any license notices the
    leads carry: show each one with the results and in every export.
    """
    job = await repo.get_job(job_id)
    # Someone else's job is as unknown as a missing one.
    if job is None or job["api_key_id"] != key.id or job["kind"] != "leads":
        raise JobNotFound(job_id)
    cost = job["cost"] or {}
    running = job["status"] == str(JobStatus.RUNNING)
    cancelled = job["status"] == str(JobStatus.CANCELLED)
    # Stopped runs keep (and are charged for) what they had; until the worker
    # has wrapped up, a stopped run still shows its rows so far.
    final = job["status"] == str(JobStatus.COMPLETED) or (cancelled and cost.get("charged"))
    partial = running or (cancelled and not final)
    leads = await repo.list_lead_results(job_id) if final or partial else []
    sources = cost.get("sources", {}) if final else cost.get("sourcesSoFar", {})
    return {
        "success": True,
        "data": {
            "id": job_id,
            "status": job["status"],
            # queued, finding, contacts, done: what it is doing right now.
            "stage": job["stage"],
            "progress": {"done": job["completed"], "of": job["total"]},
            "request": job["input"],
            "partial": partial,
            "leads": leads,
            "summary": {
                "leads": len(leads),
                "withPhone": sum(1 for x in leads if x.get("phone")),
                "withEmail": sum(1 for x in leads if x.get("emails")),
                "withPerson": sum(1 for x in leads if x.get("people")),
                "listingsFound": cost.get("listings", 0),
                "duplicatesMerged": cost.get("merged", 0),
                "country": cost.get("country"),
                "sources": sources,
                # Licence notices the rows need, to show under the results
                # and in every export. Empty when none of the sources asks.
                "attribution": attribution(leads),
            },
            "creditsUsed": cost.get("credits", 0),
            "error": job["error"],
        },
    }


@router.delete("/leads/{job_id}")
async def cancel_leads(job_id: str, key: ApiKeyDep) -> dict[str, Any]:
    """Stop a Find Leads run.

    A queued run never starts and costs nothing. A running one stops within a
    few seconds and keeps the leads it had, charged per lead as usual. Its
    status becomes `cancelled`. A finished run is not changed.
    """
    job = await repo.get_job(job_id)
    if job is None or job["api_key_id"] != key.id or job["kind"] != "leads":
        raise JobNotFound(job_id)
    if job["status"] not in ("completed", "failed", "cancelled"):
        await repo.set_job_status(job_id, JobStatus.CANCELLED)
    return await leads_status(job_id, key)
