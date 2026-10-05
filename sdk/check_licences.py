#!/usr/bin/env python3
"""Dependency-licence gate for the client SDKs. Blocking, like tools/check_licences.py.

tools/check_licences.py reads pip-licenses, so it only ever sees Python. Every
other SDK resolves its dependencies with its own package manager, and a
forbidden licence could arrive through any of them unseen. This reads what
each package manager actually resolved and fails on anything outside
MIT, Apache-2.0, BSD or ISC.

Run it from the repo root after the SDK's dependencies are installed (its
tests have run):

    python3 sdk/check_licences.py rust            # one SDK
    python3 sdk/check_licences.py --all           # every SDK found

Standard library only, so it runs in any CI job without a virtualenv.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SDK = Path(__file__).resolve().parent

# Licence identifiers accepted, compared case-insensitively after SPDX
# normalisation. Deliberately narrower than the engine's own gate.
ALLOWED_IDS = {
    "MIT",
    "MIT-0",
    "APACHE-2.0",
    "APACHE-2.0 WITH LLVM-EXCEPTION",
    "BSD-2-CLAUSE",
    "BSD-3-CLAUSE",
    "0BSD",
    "ISC",
}

# Free-text names some registries still carry instead of SPDX ids (Maven POMs,
# older nuspecs). Mapped to the id they mean.
FREE_TEXT = (
    (re.compile(r"apache.*2", re.I), "APACHE-2.0"),
    (re.compile(r"^the mit license|^mit license|^mit$", re.I), "MIT"),
    (re.compile(r"bsd.*3|new bsd|revised bsd|modified bsd", re.I), "BSD-3-CLAUSE"),
    (re.compile(r"bsd.*2|simplified bsd|freebsd", re.I), "BSD-2-CLAUSE"),
    (re.compile(r"^isc", re.I), "ISC"),
)

# Reviewed exceptions: a licence outside ALLOWED_IDS, cleared by hand for one
# SDK only. Each entry says what was checked. Keyed by (sdk, SPDX id).
REVIEWED: dict[tuple[str, str], str] = {
    # Reviewed and approved for the Rust SDK ONLY.
    #
    # Why it is needed: the ICU4X crates (icu_collections, icu_locale_core,
    # icu_normalizer(_data), icu_properties(_data), icu_provider, zerovec,
    # zerotrie, zerofrom, yoke, tinystr, litemap, writeable, potential_utf and
    # their -derive crates) and unicode-ident's data tables carry Unicode-3.0.
    # They reach every reqwest build through url -> idna, whatever TLS is
    # chosen, so an HTTP client in Rust cannot avoid them.
    #
    # Why it is acceptable: Unicode-3.0 is the Unicode data licence, OSI
    # approved and permissive: use, copy, modify and redistribute, with the
    # notice kept. No copyleft, no field-of-use limit, nothing that reaches a
    # user's own code.
    #
    # Why Rust only: no other SDK this gate checks resolves one (--all: php, go,
    # ruby, java, dotnet, elixir are all clean without it). The key is (sdk, id),
    # so a new appearance anywhere else still fails the gate and needs its own
    # review.
    ("rust", "UNICODE-3.0"): "Unicode data licence; permissive, attribution only",
}


def _normalise(token: str) -> str:
    token = token.strip().strip("()").strip()
    upper = token.upper()
    if upper in ALLOWED_IDS:
        return upper
    for pattern, spdx in FREE_TEXT:
        if pattern.search(token):
            return spdx
    return upper


def licence_ok(expression: str, reviewed: frozenset[str] = frozenset()) -> bool:
    """An SPDX-style expression: OR needs one allowed branch, AND needs all.

    Parentheses are flattened: `(MIT OR Apache-2.0) AND Unicode-3.0` is read as
    OR-groups joined by AND, which is how every expression seen here is built.
    """
    expr = expression.strip()
    if not expr:
        return False
    for conjunct in re.split(r"\s+AND\s+", expr, flags=re.I):
        branches = re.split(r"\s+OR\s+|\s*/\s*", conjunct.strip().strip("()"), flags=re.I)
        allowed = ALLOWED_IDS | reviewed
        if not any(_normalise(b) in allowed for b in branches if b.strip()):
            return False
    return True


# -- collectors: (package, version, licence expression, scope) --------------

Row = tuple[str, str, str, str]


def _run(cmd: list[str], cwd: Path) -> str:
    out = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=True)  # noqa: S603
    return out.stdout


def php() -> list[Row]:
    rows: list[Row] = []
    for scope, extra in (("runtime", ["--no-dev"]), ("dev", [])):
        data = json.loads(_run(["composer", "licenses", "--format=json", *extra], SDK / "php"))
        # An empty set is encoded as a JSON list, not an object.
        for name, info in (data.get("dependencies") or {}).items():
            if scope == "dev" and any(r[0] == name for r in rows):
                continue
            rows.append((name, info.get("version", ""), " OR ".join(info.get("license", [])), scope))
    return rows


def go() -> list[Row]:
    text = (SDK / "go" / "go.mod").read_text(encoding="utf-8")
    required = re.findall(r"^\s*(?:require\s+)?([\w.\-/]+\.[\w.\-/]+)\s+v[\w.\-+]+", text, re.M)
    # A standard-library-only module has no requirements to judge; anything
    # listed has not been reviewed yet.
    return [(name, "", "", "runtime") for name in required if not name.startswith("module")]


def ruby() -> list[Row]:
    text = (SDK / "ruby" / "snoopscan.gemspec").read_text(encoding="utf-8")
    deps = re.findall(r"add_(?:runtime_)?dependency\s*\(?\s*[\"']([^\"']+)", text)
    return [(name, "", "", "runtime") for name in deps]


def java() -> list[Row]:
    root = SDK / "java"
    _run(
        ["mvn", "-B", "-q", "dependency:list", "-DoutputFile=target/deps.txt",
         "-DexcludeTransitive=false", "-DincludeScope=test"],
        root,
    )
    rows: list[Row] = []
    m2 = Path.home() / ".m2" / "repository"
    for line in (root / "target" / "deps.txt").read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s+([\w.\-]+):([\w.\-]+):jar:(?:[\w.\-]+:)?([\w.\-]+):(\w+)", line)
        if not m:
            continue
        group, artifact, version, scope = m.groups()
        rows.append((f"{group}:{artifact}", version, _pom_licence(m2, group, artifact, version), scope))
    return rows


def _pom_licence(m2: Path, group: str, artifact: str, version: str, depth: int = 0) -> str:
    pom = m2 / Path(*group.split(".")) / artifact / version / f"{artifact}-{version}.pom"
    if not pom.is_file() or depth > 5:
        return ""
    tree = ET.parse(pom)
    ns = {"m": "http://maven.apache.org/POM/4.0.0"}
    names = [n.text or "" for n in tree.findall("./m:licenses/m:license/m:name", ns)]
    if names:
        # Several <license> blocks mean the user may choose (dual licensing).
        return " OR ".join(n.strip() for n in names)
    parent = tree.find("./m:parent", ns)
    if parent is None:
        return ""
    get = lambda tag: (parent.findtext(f"m:{tag}", default="", namespaces=ns) or "").strip()  # noqa: E731
    return _pom_licence(m2, get("groupId"), get("artifactId"), get("version"), depth + 1)


# Old nuspecs name a licence by URL only. Each URL here was opened and read.
LICENCE_URLS = {
    # xunit.abstractions 2.0.x predates nuspec licence expressions; the file
    # is xunit's own Apache-2.0 licence text.
    "https://raw.githubusercontent.com/xunit/xunit/master/license.txt": "Apache-2.0",
}


def dotnet() -> list[Row]:
    rows: list[Row] = []
    packages = Path.home() / ".nuget" / "packages"
    for assets in sorted((SDK / "dotnet").glob("**/obj/project.assets.json")):
        data = json.loads(assets.read_text(encoding="utf-8"))
        project = data.get("project", {}).get("restore", {}).get("projectName", "")
        scope = "test" if project.endswith(".Tests") else "runtime"
        for key, lib in data.get("libraries", {}).items():
            if lib.get("type") != "package":
                continue
            name, version = key.split("/", 1)
            rows.append((name, version, _nuspec_licence(packages, name, version), scope))
    return sorted(set(rows))


def _nuspec_licence(packages: Path, name: str, version: str) -> str:
    folder = packages / name.lower() / version.lower()
    for nuspec in folder.glob("*.nuspec"):
        text = nuspec.read_text(encoding="utf-8-sig")
        m = re.search(r"<license\s+type=\"expression\"\s*>([^<]+)</license>", text)
        if m:
            return m.group(1).strip()
        m = re.search(r"<licenseUrl>([^<]+)</licenseUrl>", text)
        if m:
            url = m.group(1).strip()
            return LICENCE_URLS.get(url, f"URL {url}")
    return ""


def rust() -> list[Row]:
    meta = json.loads(
        _run(["cargo", "metadata", "--format-version", "1", "--locked"], SDK / "rust")
        if (SDK / "rust" / "Cargo.lock").exists()
        else _run(["cargo", "metadata", "--format-version", "1"], SDK / "rust")
    )
    by_id = {p["id"]: p for p in meta["packages"]}
    nodes = {n["id"]: n for n in meta["resolve"]["nodes"]}
    root = meta["resolve"]["root"]

    def reach(dev: bool) -> set[str]:
        seen: set[str] = set()
        stack = [root]
        while stack:
            cur = stack.pop()
            for dep in nodes[cur]["deps"]:
                kinds = {k["kind"] for k in dep["dep_kinds"]}
                if cur == root and not dev and kinds == {"dev"}:
                    continue
                if dep["pkg"] not in seen:
                    seen.add(dep["pkg"])
                    stack.append(dep["pkg"])
        return seen

    runtime = reach(dev=False)
    rows: list[Row] = []
    for pid in reach(dev=True):
        p = by_id[pid]
        rows.append((p["name"], p["version"], p.get("license") or "", "runtime" if pid in runtime else "dev"))
    return sorted(rows)


def elixir() -> list[Row]:
    root = SDK / "elixir"
    lock = (root / "mix.lock").read_text(encoding="utf-8")
    rows: list[Row] = []
    for name, version in re.findall(r'"([\w]+)":\s*\{:hex,\s*:\w+,\s*"([^"]+)"', lock):
        meta = root / "deps" / name / "hex_metadata.config"
        text = meta.read_text(encoding="utf-8") if meta.is_file() else ""
        m = re.search(r'\{<<"licenses">>,\s*\[(.*?)\]\}', text, re.S)
        licences = re.findall(r'<<"([^"]+)">>', m.group(1)) if m else []
        rows.append((name, version, " OR ".join(licences), "locked"))
    return rows


COLLECTORS = {
    "php": php,
    "go": go,
    "ruby": ruby,
    "java": java,
    "dotnet": dotnet,
    "rust": rust,
    "elixir": elixir,
}


def check(sdk: str) -> list[str]:
    failures: list[str] = []
    rows = COLLECTORS[sdk]()
    reviewed = frozenset(spdx for (lang, spdx) in REVIEWED if lang == sdk)
    for name, version, licence, scope in rows:
        if not licence_ok(licence, reviewed):
            shown = licence or "no licence metadata"
            failures.append(f"{sdk}: {name} {version} ({scope}): {shown}")
    print(f"{sdk}: {len(rows)} dependencies checked, {len(failures)} refused")
    return failures


def main(argv: list[str]) -> int:
    names = [a for a in argv[1:] if not a.startswith("-")]
    if "--all" in argv:
        names = [n for n in COLLECTORS if (SDK / n).is_dir()]
    unknown = [n for n in names if n not in COLLECTORS]
    if not names or unknown:
        print(f"usage: check_licences.py [--all] {{{','.join(COLLECTORS)}}} ...", file=sys.stderr)
        return 2
    failures = [f for n in names for f in check(n)]
    if failures:
        print("\nSDK LICENCE GATE FAILED:\n", file=sys.stderr)
        for f in failures:
            print(f"  x {f}", file=sys.stderr)
        print(
            "\nReplace the dependency, or review it and add a REVIEWED entry that says why.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
