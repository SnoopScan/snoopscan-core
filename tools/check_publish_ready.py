#!/usr/bin/env python3
"""Pre-publication gate. Run before the repository is ever made public.

Publishing is one-way. A secret pushed to a public repository is compromised
the moment it lands — rotating it afterwards is the only remedy, and rewriting
history does not help once it has been cloned or indexed. So the checks that
matter run BEFORE, not as a post-mortem.

    python tools/check_publish_ready.py

Every check is a blocking failure, not a warning. A warning on a one-way
action is a warning nobody acts on.

What this does NOT do: decide whether to publish. That is a commercial
decision. This only reports whether the repository is safe to.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Files that must never have entered history, in any commit, ever.
NEVER_COMMITTED = re.compile(
    r"(^|/)\.env$|(^|/)\.env\.(?!example)|\.pem$|\.key$|\.p12$|"
    r"(^|/)id_rsa|(^|/)credentials(\.json|\.yml|\.yaml)?$"
)

# Domains a fixture is allowed to use. Constraint C3: no real identifiers.
# RFC 2606 / 6761 reserve the first four for exactly this purpose.
FIXTURE_DOMAINS = (
    "example.com",
    "example.org",
    "example.net",
    "example.edu",
    ".invalid",
    ".test",
    ".localhost",
    # RFC 2606 reserves `.example` as a TLD, not only `example.com`. Without
    # it, addresses at geo.example and northwind.example — which cannot be
    # registered by anyone — were reported as real people.
    ".example",
    "localhost",
    # Project fixture domains, deliberately not real registrations.
    "acmeworks.io",
    "example-vendor.com",
    "other.com",
    "b.io",
    "genuinecompany.io",
)

# Any domain containing this is self-evidently a fixture.
FIXTURE_MARKER = "fixture"

# Local parts that name nobody. The risk C3 guards against is committing a
# REAL individual's address — one we scraped. `someone@gmail.com` identifies no
# one, and the freemail/disposable classifier tests cannot be written without
# naming real provider domains. So the domain alone is not the signal; an
# address is only a problem when a real domain carries a name-shaped local part.
GENERIC_LOCAL_PARTS = frozenset(
    {
        "someone",
        "anyone",
        "anyone-else",
        "user",
        "test",
        "tester",
        "example",
        "foo",
        "bar",
        "baz",
        "admin",
        "info",
        "contact",
        "sales",
        "support",
        "hello",
        "noreply",
        "no-reply",
        "postmaster",
        "abuse",
        "agency",
        "founder",
        "keep",
        "mystery",
        "bounced",
        "your",
        "de",
        "fr",
        "uk",
        "a",
        "b",
        "bob",
        "alice",
        "sarah",
        "hi",
        "name",
        "real",
        "first.last",
        "first.last+tag",
        # The SSH login every code host uses (git@github.com, git@gitlab.com),
        # as in a Maven pom's <developerConnection>. A service account, not a
        # person; a named login at the same host is still caught.
        "git",
    }
)

# Placeholders that mean "someone has not filled this in yet". Publishing with
# these in place ships a broken link from the README of a project whose whole
# purpose is to be a funnel.
PLACEHOLDERS = ("github.com/OWNER", "YOUR_", "CHANGEME", "xxxxx", "TODO:")

EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@([A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b")

SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".ruff_cache", ".mypy_cache"}

# Files that must contain the very things this tool looks for, because they
# prove it still catches them. Excluding them is not weakening the gate — a
# checker that flags its own test fixtures reports a problem on every clean
# run, and a gate that always fails is one people learn to skip.
SELF_REFERENTIAL = {
    "check_publish_ready.py",
    "test_publish_ready.py",
    "publish-check.yml",
    "publish_allowlist.txt",
}


def git() -> str:
    """Resolve git once, by absolute path.

    Invoking a bare name leaves which binary runs up to PATH, and this tool's
    whole job is to be trusted about what is in the repository.
    """
    found = shutil.which("git")
    if found is None:
        print("git is not on PATH.", file=sys.stderr)
        raise SystemExit(2)
    return found


def tracked_files() -> list[Path]:
    out = subprocess.run(  # noqa: S603
        [git(), "ls-files"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    if out.returncode != 0:
        return []
    return [ROOT / line for line in out.stdout.splitlines() if line]


def readable(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------


def check_no_secret_file_in_history() -> list[str]:
    """A secret is compromised the moment the commit lands, not when merged."""
    out = subprocess.run(  # noqa: S603
        [git(), "log", "--all", "--diff-filter=A", "--name-only", "--pretty=format:"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode != 0:
        return ["could not read git history — run this inside the repository"]

    offenders = sorted({p for p in out.stdout.splitlines() if p and NEVER_COMMITTED.search(p)})
    return [
        f"{p} was added in some commit. It is in history even if deleted since — "
        f"rotate the credential, do not just remove the file."
        for p in offenders
    ]


def check_env_is_ignored() -> list[str]:
    gitignore = readable(ROOT / ".gitignore")
    problems = []
    if ".env" not in gitignore:
        problems.append(".gitignore does not cover .env")
    if (ROOT / ".env").exists():
        out = subprocess.run(  # noqa: S603
            [git(), "check-ignore", ".env"], cwd=ROOT, capture_output=True, text=True, check=False
        )
        if out.returncode != 0:
            problems.append(".env exists and is NOT ignored — it would be published")
    return problems


def check_no_real_addresses(files: list[Path]) -> list[str]:
    """Constraint C3. Fixtures use reserved domains; anything else is a real
    person or company and must not be committed."""
    problems = []
    for path in files:
        if path.suffix in {".png", ".jpg", ".gz", ".ico", ".woff2"}:
            continue
        if path.name in SELF_REFERENTIAL:
            continue
        for line_no, line in enumerate(readable(path).splitlines(), 1):
            for match in EMAIL.finditer(line):
                domain = match.group(1).lower()
                local = match.group(0).split("@", 1)[0].lower()
                # Reserved domains at any TLD, including subdomains:
                # example.com, example.co.uk, sub.example.co.uk.
                if re.search(r"(^|\.)example[.\-]", domain):
                    continue
                if any(domain == d or domain.endswith(d) for d in FIXTURE_DOMAINS):
                    continue
                if FIXTURE_MARKER in domain:
                    continue
                if local in GENERIC_LOCAL_PARTS:
                    continue
                rel = path.relative_to(ROOT)
                problems.append(
                    f"{rel}:{line_no} contains {match.group(0)} — not a reserved "
                    f"fixture domain (constraint C3)"
                )
    return problems


def check_no_placeholders(files: list[Path]) -> list[str]:
    problems = []
    for path in files:
        if path.name in SELF_REFERENTIAL:
            continue
        text = readable(path)
        for placeholder in PLACEHOLDERS:
            if placeholder in text:
                rel = path.relative_to(ROOT)
                problems.append(f"{rel} still contains the placeholder {placeholder!r}")
    return problems


def _denylist() -> list[re.Pattern[str]] | None:
    """Extra terms the tree must not contain, from a file named in
    PUBLISH_DENYLIST.

    The terms are kept outside the repository, because listing them here
    would publish them. Run without it, the check says it was skipped rather
    than claiming a pass it did not make.
    """
    path = os.environ.get("PUBLISH_DENYLIST")
    if not path or not Path(path).exists():
        return None
    patterns = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            patterns.append(re.compile(line, re.IGNORECASE))
    return patterns


def check_no_operational_disclosure(files: list[Path]) -> list[str]:
    """No supplier names, hosting details or incident write-ups in public code.

    Engineering comments get written against real runs, and a real run names
    the provider, the server's location and the site involved. None of that
    belongs in a published file.
    """
    patterns = _denylist()
    if patterns is None:
        return ["SKIPPED: no PUBLISH_DENYLIST given"]
    problems = []
    for path in files:
        if path.suffix in {".png", ".jpg", ".gz", ".ico", ".woff2"}:
            continue
        for line_no, line in enumerate(readable(path).splitlines(), 1):
            for pattern in patterns:
                if pattern.search(line):
                    rel = path.relative_to(ROOT)
                    problems.append(
                        f"{rel}:{line_no} matches the private denylist ({pattern.pattern!r})"
                    )
    return problems


# --------------------------------------------------------------------------
# History, hosting and operations: what an engineering diary leaks
# --------------------------------------------------------------------------
#
# Comments written against a real run carry its date, its numbers, the host it
# ran on and the supplier it went through. None of that helps a contributor,
# and all of it helps a competitor or an attacker. These checks are generic on
# purpose: they name no supplier and no host, so they can live in this file.
#
# Genuine cases go in tools/publish_allowlist.txt, one per line:
#     <check> <path glob> <regex matched against the flagged text>
# where <check> is one of: dated, ip, path, alias, operator.

ALLOWLIST = ROOT / "tools" / "publish_allowlist.txt"

_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
# "Sep 2026", "September, 2026", "6 Sep 2026", and an ISO date 2026-09-06.
DATED = re.compile(rf"(?i)\b{_MONTH}\.?,? +(?:19|20)\d\d\b|\b(?:19|20)\d\d-[01]\d-[0-3]\d\b")
# `Chrome/124.0.0.0` is a version, not an address: skip a dotted quad that
# follows `<letter>/`.
IPV4 = re.compile(r"(?<![\w.])(?<![A-Za-z]/)(?:\d{1,3}\.){3}\d{1,3}(?![\w.]*\d)")
IPV6 = re.compile(r"(?<![\w:])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![\w:.])")
OPERATOR_PATH = re.compile(r"(?<![\w.])/(?:srv|Users)/")
# A supplier hidden behind a letter is still a supplier, and the letters are
# a map the next reader fills in. Name the role ("a proxy provider") instead.
SUPPLIER_ALIAS = re.compile(
    r"(?i:\b(?:vendor|supplier|provider|proxy)_[a-z]\b)"
    r"|\b(?:[Vv]endor|[Ss]upplier|[Pp]rovider) [A-D]\b"
)
# Workflows are read by everyone who opens the Actions tab.
WORKFLOW_PRIVATE = re.compile(r"(?i)\bprivate (?:repo|repository)\b|pre[-_]push|denylist")

_HASH_COMMENT = {
    ".yml",
    ".yaml",
    ".toml",
    ".sh",
    ".ex",
    ".exs",
    ".rb",
    ".cfg",
    ".ini",
    ".mako",
    ".nft",
    ".service",
    ".path",
    ".txt",
}
_SLASH_COMMENT = {".ts", ".js", ".mjs", ".cjs", ".go", ".rs", ".java", ".cs", ".php", ".kt"}
_WHOLE_TEXT = {".md", ".rst", ".xml", ".html", ".csproj", ".template", ".plist"}
_HASH_NAMES = {"Dockerfile", ".gitignore", ".dockerignore", ".env.example", "Makefile"}
_NOT_TEXT = {".png", ".jpg", ".jpeg", ".gif", ".gz", ".zip", ".ico", ".woff", ".woff2", ".pdf"}


def _rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _allowlist() -> list[tuple[str, str, re.Pattern[str]]]:
    if not ALLOWLIST.exists():
        return []
    rules = []
    for raw in readable(ALLOWLIST).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 2)
        if len(parts) == 3:
            rules.append((parts[0], parts[1], re.compile(parts[2])))
    return rules


def _allowed(
    check: str, rel: str, text: str, rules: list[tuple[str, str, re.Pattern[str]]]
) -> bool:
    import fnmatch

    return any(
        c == check and fnmatch.fnmatch(rel, glob) and pattern.search(text)
        for c, glob, pattern in rules
    )


def _python_prose(text: str) -> list[tuple[int, str]]:
    """Comments and docstrings of a Python module, by line. String literals in
    CODE are data (a test's timestamp, a fixture date) and are not prose."""
    import ast
    import io
    import tokenize

    out: list[tuple[int, str]] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                out.append((tok.start[0], tok.string))
    except (tokenize.TokenError, SyntaxError):
        return list(enumerate(text.splitlines(), 1))
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return list(enumerate(text.splitlines(), 1))
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(body, list):
            continue
        for stmt in body:
            if (
                isinstance(stmt, ast.Expr)
                and isinstance(stmt.value, ast.Constant)
                and isinstance(stmt.value.value, str)
            ):
                for offset, line in enumerate(stmt.value.value.splitlines()):
                    out.append((stmt.lineno + offset, line))
    return out


def prose_lines(path: Path) -> list[tuple[int, str]]:
    """The human-written prose in a file: comments, docstrings and documents.

    Code and data are left alone. A JSON fixture or a lock file holds dates
    and addresses that are somebody else's facts, not our diary.
    """
    text = readable(path)
    if not text:
        return []
    if path.suffix == ".py":
        return _python_prose(text)
    lines = list(enumerate(text.splitlines(), 1))
    if path.suffix in _WHOLE_TEXT:
        return lines
    if path.suffix in _HASH_COMMENT or path.name in _HASH_NAMES:
        found = []
        for no, line in lines:
            stripped = line.lstrip()
            if stripped.startswith("#"):
                found.append((no, stripped))
            elif " #" in line:
                found.append((no, line.split(" #", 1)[1]))
        return found
    if path.suffix in _SLASH_COMMENT:
        found = []
        for no, line in lines:
            stripped = line.lstrip()
            if stripped.startswith(("//", "/*", "*")):
                found.append((no, stripped))
            elif " // " in line:
                found.append((no, line.split(" // ", 1)[1]))
        return found
    return []


def _skip_for_prose(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return (
        rel.startswith("engine/tests/fixtures/")
        or name.startswith("LICENSE")
        or name in SELF_REFERENTIAL
        or name.endswith(".lock")
        or name == "package-lock.json"
    )


def check_no_dated_history(files: list[Path]) -> list[str]:
    """A date in a comment is a diary entry: "measured 5 Oct", "broke on the
    6th". The rule it taught belongs in the comment; the day it was learned
    does not."""
    rules = _allowlist()
    problems = []
    for path in files:
        rel = _rel(path)
        if path.suffix in _NOT_TEXT or _skip_for_prose(rel):
            continue
        for line_no, line in prose_lines(path):
            for match in DATED.finditer(line):
                if _allowed("dated", rel, line, rules):
                    continue
                problems.append(f"{rel}:{line_no} dates our history ({match.group(0)!r})")
    return problems


def _public_ip(candidate: str) -> bool:
    import ipaddress

    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    return address.is_global and not address.is_multicast


def check_no_public_ip_literals(files: list[Path]) -> list[str]:
    """No routable address in a published file.

    A resolver, a gateway or a server address identifies who hosts us. Reserved
    and documentation ranges (RFC 1918, RFC 5737, RFC 3849, loopback,
    link-local) are what examples and tests are for.
    """
    rules = _allowlist()
    problems = []
    for path in files:
        rel = _rel(path)
        name = path.name
        if path.suffix in _NOT_TEXT or name in SELF_REFERENTIAL or name.startswith("LICENSE"):
            continue
        if name.endswith(".lock") or name == "package-lock.json":
            continue
        for line_no, line in enumerate(readable(path).splitlines(), 1):
            candidates = IPV4.findall(line) + IPV6.findall(line)
            for candidate in candidates:
                if not _public_ip(candidate):
                    continue
                if _allowed("ip", rel, candidate, rules):
                    continue
                problems.append(f"{rel}:{line_no} carries a routable address {candidate}")
    return problems


def check_no_operator_paths(files: list[Path]) -> list[str]:
    """/srv/<us> is a server layout and /Users/<name> is somebody's laptop."""
    rules = _allowlist()
    problems = []
    for path in files:
        rel = _rel(path)
        if path.suffix in _NOT_TEXT or path.name in SELF_REFERENTIAL:
            continue
        for line_no, line in enumerate(readable(path).splitlines(), 1):
            match = OPERATOR_PATH.search(line)
            if match and not _allowed("path", rel, line, rules):
                problems.append(f"{rel}:{line_no} names an operator path: {line.strip()[:80]}")
    return problems


def check_no_supplier_aliases(files: list[Path]) -> list[str]:
    """`vendor_a`, "Provider B": a supplier with the name filed off."""
    rules = _allowlist()
    problems = []
    for path in files:
        rel = _rel(path)
        if path.suffix in _NOT_TEXT or path.name in SELF_REFERENTIAL:
            continue
        for line_no, line in enumerate(readable(path).splitlines(), 1):
            for match in SUPPLIER_ALIAS.finditer(line):
                if not _allowed("alias", rel, line, rules):
                    problems.append(f"{rel}:{line_no} aliases a supplier ({match.group(0)!r})")
    return problems


def check_no_operator_files(files: list[Path]) -> list[str]:
    """Deployment files and internal tools stay in the private tree.

    deploy/ is specific to whoever runs the hosted service: firewall rules,
    backup jobs, service units. tools/ ships only what check_split declares
    public. A workflow must not lean on a tool that is not here, or talk
    about the private side.
    """
    split_root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(split_root))
    from tools.check_split import classify

    rules = _allowlist()
    problems = []
    for path in files:
        rel = _rel(path)
        if rel.startswith("deploy/") and not _allowed("operator", rel, rel, rules):
            problems.append(f"{rel} is a deployment file; deploy/ is never published")
        elif (
            rel.startswith("tools/")
            and classify(split_root / rel) != "public"
            and not _allowed("operator", rel, rel, rules)
        ):
            problems.append(f"{rel} is an internal tool (not public in check_split)")
        if rel.startswith(".github/workflows/"):
            text = readable(path)
            for line_no, line in enumerate(text.splitlines(), 1):
                if WORKFLOW_PRIVATE.search(line) and not _allowed("operator", rel, line, rules):
                    problems.append(f"{rel}:{line_no} talks about the private side: {line.strip()}")
                for ref in re.findall(r"\b(?:tools|deploy)/[\w./-]+", line):
                    if not (ROOT / ref).exists():
                        problems.append(f"{rel}:{line_no} runs {ref}, which is not in this tree")
    return problems


def check_env_example_has_no_real_values() -> list[str]:
    """`.env.example` is the one env file that IS published. A real value in it
    is a secret published deliberately."""
    example = ROOT / ".env.example"
    if not example.exists():
        return [".env.example is missing — a self-hoster has nothing to copy"]

    problems = []
    for line_no, line in enumerate(readable(example).splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        _, _, value = line.partition("=")
        value = value.strip().strip("\"'")
        if not value:
            continue
        # A template is a placeholder by construction.
        if "{" in value:
            continue
        # Anything naming a reserved domain is a documented example, not a secret.
        if "example." in value or ".invalid" in value or "localhost" in value:
            continue
        # A COMMA-separated list is a setting, not a secret. Length alone was
        # the test, and `searxng,duckduckgo` — a documented default ladder — is
        # nineteen characters, so it read as a credential. A key is opaque; a
        # list of names is not, whatever its length.
        if "," in value:
            continue
        # Nor is anything with a SPACE in it. No provider issues a key, token
        # or DSN containing whitespace — an unquoted env value with a space is
        # already broken for most parsers, which is why nobody mints one. A
        # published User-Agent such as `SnoopScan (+https://snoopscan.com/bot)`
        # is a public identifier that SHOULD be the real thing here. Same shape
        # as the comma rule above — a key is opaque, and a sentence is not.
        if any(ch.isspace() for ch in value):
            continue
        # A long opaque value is a real credential; a short word is a default.
        if len(value) >= 16 and not value.startswith(("http", "postgres", "redis", "<", "your")):
            problems.append(
                f".env.example:{line_no} looks like a real value, not a placeholder: "
                f"{value[:24]}..."
            )
    return problems


# Provider key formats, so a scan can tell a real one from a stand-in. A
# Stripe live secret key is 107 characters; the 38-character `sk_live_...` in
# the gate's own tests is a fixture, written to prove the gate CATCHES one.
# Without the length rule, every scan reports those fixtures as false alarms.
_KEY_SHAPES: tuple[tuple[str, str, int], ...] = (
    ("sk_live_", "Stripe live secret key", 100),
    ("rk_live_", "Stripe restricted key", 100),
    ("ghp_", "GitHub personal access token", 36),
    ("xoxb-", "Slack bot token", 50),
    ("AKIA", "AWS access key id", 20),
)


def looks_like_a_real_key(value: str) -> str | None:
    """The provider name when `value` is a credential of a real shape.

    Length is the discriminator that matters: a fixture is written short
    precisely so it cannot be used, and a real key cannot be short and still
    be a key. Publishable keys (`pk_live_`) are deliberately absent — they are
    designed to sit in public web pages, and ours arrive inside captured
    fixtures of OTHER people's pages, where they belong.
    """
    for prefix, name, minimum in _KEY_SHAPES:
        if value.startswith(prefix) and len(value) >= minimum:
            return name
    return None


def check_no_real_keys(files: list[Path]) -> list[str]:
    """A credential of a real shape in a file we are about to publish.

    Deliberately narrow. The broad "long opaque string" heuristic belongs to
    `.env.example`, where every value is meant to be a placeholder; applied to
    source it would flag hashes, fixtures and test vectors endlessly, and a
    check that cries wolf gets switched off.
    """
    import re

    token = re.compile(r"[A-Za-z0-9_\-]{16,}")
    problems = []
    for path in files:
        for line_no, line in enumerate(readable(path).splitlines(), 1):
            for candidate in token.findall(line):
                provider = looks_like_a_real_key(candidate)
                if provider:
                    problems.append(
                        f"{path}:{line_no} carries what looks like a real "
                        f"{provider}: {candidate[:12]}..."
                    )
    return problems


def check_licences_present() -> list[str]:
    problems = []
    for required in ("LICENSE", "README.md"):
        if not (ROOT / required).exists():
            problems.append(f"{required} is missing")
    licence = readable(ROOT / "LICENSE")
    if licence and "GNU AFFERO GENERAL PUBLIC LICENSE" not in licence:
        problems.append("LICENSE is not the AGPL text the project declares")
    return problems


def check_public_core_stands_alone() -> list[str]:
    """The open core must import and run with the proprietary modules absent.

    This is the claim the whole open-core split rests on, and the only way to
    check it is to actually remove them. Done on a COPY — never the real tree.
    """
    import os

    from tools.check_split import PROPRIETARY_PREFIXES

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "repo"
        shutil.copytree(
            ROOT,
            target,
            ignore=shutil.ignore_patterns(*SKIP_DIRS, "*.pyc"),
            symlinks=True,
        )
        for prefix in PROPRIETARY_PREFIXES:
            victim = target / prefix
            if victim.is_dir():
                shutil.rmtree(victim)
            elif victim.exists():
                victim.unlink()

        probe = (
            "import engine.api.app, engine.core.scrape_service, "
            "engine.core.extract.router, engine.workers.scheduler; print('ok')"
        )
        env = dict(os.environ, PYTHONPATH=str(target))
        out = subprocess.run(  # noqa: S603
            [sys.executable, "-c", probe],
            cwd=target,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        if out.returncode != 0:
            tail = (out.stderr or "").strip().splitlines()[-3:]
            return [
                "the public core does NOT import without the proprietary modules: "
                + " / ".join(tail)
            ]
    return []


def check_public_suite_is_green() -> list[str]:
    """The exported suite must PASS, not merely import.

    `check_public_core_stands_alone` proves the core imports with the
    proprietary modules absent. That is a weaker claim than it sounds: a test
    can import cleanly and still fail outside, for example one that asserts
    WAF vendor detection when the signature database is withheld — a page
    that is BLOCKED with it reads as THIN without it, correctly, and the
    assertion is untrue in the open core.

    A red suite is the worst first impression a repository can make, and it is
    invisible from the private tree by construction.
    """
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", "engine/tests", "-q", "-x", "--no-header"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode != 0:
        # A real test failure reports on stdout; pytest not being installed
        # at all — or any other crash before pytest's own reporting starts —
        # goes to stderr instead, so fall back to it for the message.
        tail = (out.stdout or "").strip().splitlines()[-4:]
        if not tail:
            tail = (out.stderr or "").strip().splitlines()[-4:]
        return ["the exported test suite does NOT pass: " + " / ".join(tail)]
    return []


# --------------------------------------------------------------------------


CHECKS = (
    ("No secret file ever committed", check_no_secret_file_in_history),
    ("`.env` is ignored", check_env_is_ignored),
    ("`.env.example` holds no real values", check_env_example_has_no_real_values),
    ("Licence and README present", check_licences_present),
    ("Public core runs without proprietary modules", check_public_core_stands_alone),
    ("Exported test suite passes", check_public_suite_is_green),
)

FILE_CHECKS = (
    ("No real email addresses (C3)", check_no_real_addresses),
    ("No unfilled placeholders", check_no_placeholders),
    ("No supplier, hosting or incident disclosure", check_no_operational_disclosure),
    ("No real provider keys", check_no_real_keys),
    ("No dated history in comments or docs", check_no_dated_history),
    ("No routable IP addresses", check_no_public_ip_literals),
    ("No server or laptop paths", check_no_operator_paths),
    ("No aliased suppliers", check_no_supplier_aliases),
    ("No deployment files or internal tools", check_no_operator_files),
)


def main() -> int:
    files = tracked_files()
    if not files:
        print("No tracked files found. Is this a git repository?", file=sys.stderr)
        return 2

    print(f"Pre-publication check — {len(files)} tracked files\n")
    failures: list[str] = []

    for label, check in CHECKS:
        problems = check()
        print(f"  {'PASS' if not problems else 'FAIL'}  {label}")
        failures.extend(problems)

    for label, file_check in FILE_CHECKS:
        problems = file_check(files)
        print(f"  {'PASS' if not problems else 'FAIL'}  {label}")
        failures.extend(problems)

    if failures:
        # Flush the summary before writing to stderr. Without this the two
        # streams interleave and the failure list appears ABOVE the checks it
        # refers to — which is how a truncated read of this output made two
        # problems look like one.
        sys.stdout.flush()
        print(f"\nNOT READY TO PUBLISH — {len(failures)} problem(s):\n", file=sys.stderr)
        for failure in failures[:40]:
            print(f"  x {failure}", file=sys.stderr)
        if len(failures) > 40:
            print(f"  ... and {len(failures) - 40} more", file=sys.stderr)
        return 1

    print("\nSafe to publish. This says nothing about WHETHER to — only that it is safe to.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
