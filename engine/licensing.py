"""The one list of what is withheld from the Corresponding Source.

Separate copies of this list drift. The CI gate (`tools/check_split.py`),
`LICENSE-PROPRIETARY` and the list `/v1/source` serves to users — the only one
carrying the AGPL section 13 obligation — must agree exactly; a copy pinned only
by a non-empty check can silently promise the source of components that are in
fact withheld.

Everything now derives from `WITHHELD` below: the gate classifies against it,
`/v1/source` excepts exactly it, and LICENSE-PROPRIETARY is GENERATED from it by
`tools/render_licence.py` — no longer prose anybody has to remember to update.

A leaf module with no imports, so the CI gate can read it without importing the
engine it is checking.
"""

from __future__ import annotations

# path -> the short name the licence file prints for it. Names only: what a
# withheld part does is not described in public.
WITHHELD: dict[str, str] = {
    "engine/authority": "domain metrics add-on",
    "engine/core/proxy": "proxy layer",
    "engine/core/fetch/browser_pool.py": "hosted fetch infrastructure",
    "engine/core/fetch/traffic.py": "hosted fetch infrastructure",
    "engine/core/fetch/asset_rules.yaml": "hosted fetch infrastructure",
    "engine/core/fetch/asset_cache.py": "hosted fetch infrastructure",
    "engine/core/fetch/relay.py": "hosted fetch infrastructure",
    "engine/core/fetch/tier2_browser.py": "hosted fetch infrastructure",
    "engine/core/fetch/tier3_stealth.py": "hosted fetch infrastructure",
    "engine/core/fetch/tier3h_camoufox.py": "hosted fetch infrastructure",
    "engine/core/fetch/captcha_checkbox.py": "hosted fetch infrastructure",
    "engine/core/fetch/captcha_evidence.py": "hosted fetch infrastructure",
    "engine/knowledge": "hosted fetch tuning data",
    "engine/leadgen": "lead tools",
    "engine/leads": "Find Leads",
    "engine/core/auctions": "domain marketplace data",
    "engine/core/domain_archive": "domain report",
    "engine/core/domain_report.py": "domain report",
    "engine/core/domain_history.py": "domain report",
    "engine/core/domain_site.py": "domain report",
    "engine/core/domain_signals.py": "domain report",
    "engine/core/domain_links.py": "domain report",
    "engine/api/routes/domain_report.py": "domain report",
}

PROPRIETARY_PREFIXES: tuple[str, ...] = tuple(WITHHELD)


def offer_paths() -> tuple[str, ...]:
    """The same paths as directory-style strings, for the public source offer.

    A reader of `/v1/source` is being told which trees are absent, so a
    directory reads better with its trailing slash; a file is left alone.
    """
    # A path whose last part has an extension is a FILE (a module, or a data
    # file like asset_rules.yaml); only a bare name is a directory.
    return tuple(p if "." in p.rsplit("/", 1)[-1] else f"{p}/" for p in PROPRIETARY_PREFIXES)


LICENCE_HEADER = """Proprietary licence — NOT covered by the AGPL

Copyright (c) 2026. All rights reserved.

The modules listed below are proprietary. They are NOT licensed under the GNU
Affero General Public License that covers the rest of this repository, and no
permission is granted to use, copy, modify or distribute them.
"""

LICENCE_FOOTER = """
These are excluded from the public distribution. The authoritative list is
engine/licensing.py, enforced in CI by tools/check_split.py: the open core must
build, import and run with every file above absent.

If you have received a copy of these files, you are not licensed to use them.

This file is GENERATED from engine/licensing.py — run tools/render_licence.py
after changing that list. Do not edit it by hand.
"""


def render_licence() -> str:
    """LICENSE-PROPRIETARY, built from WITHHELD. One list, one file."""
    width = max(len(p) for p in offer_paths()) + 2
    lines = [
        f"  {path:<{width}}{WITHHELD[key]}"
        for key, path in zip(PROPRIETARY_PREFIXES, offer_paths(), strict=True)
    ]
    return f"{LICENCE_HEADER}\n" + "\n".join(lines) + "\n" + LICENCE_FOOTER
