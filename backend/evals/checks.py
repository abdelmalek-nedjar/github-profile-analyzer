# structural scoring of one analysis
#
# these catch the model being confidently wrong or structurally thin. they
# cannot tell you whether "advanced junior engineer" is the right call -- that
# is the judgement field in golden.jsonl, and it is yours.

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

# a backticked token that could plausibly be a repository name
_TICKED = re.compile(r"`([^`\n]{2,60})`")
# a bullet whose first thing is a ticked name followed by a colon. that shape is
# the model presenting something as one of this person's projects, so a name
# there that does not exist is a fabrication rather than a library it mentioned.
_PROJECT_BULLET = re.compile(r"^\s*[*\-+]\s+\**`([^`\n]{2,60})`\**\s*[:—-]", re.M)
# things that are ticked constantly and are never repository claims
_NOT_REPOS = {
    "package.json", "requirements.txt", "pyproject.toml", "go.mod", "cargo.toml",
    "readme", "readme.md", "dockerfile", "makefile", ".env", "uv.lock",
}

_LEVEL_WORDS = re.compile(
    r"\b(junior|mid[- ]?level|intermediate|senior|staff|principal|lead|"
    r"entry[- ]?level|early[- ]?career|student|beginner|expert|advanced)\b",
    re.I,
)
_RATIONALE_CUES = re.compile(
    r"\b(because|reasoning|evidence|supports?|suggests?|indicates?|"
    r"change my mind|based on|demonstrat\w+|hallmark|shows?)\b",
    re.I,
)
_CONFIDENCE_CUES = re.compile(
    r"\b(private|employer|internal|not visible|invisible|only the public)\b", re.I
)
_REPO_COUNT = re.compile(r"\b(\d{1,4})\s+(?:public\s+)?repositor", re.I)

_SHIFT_CLAIM = re.compile(
    r"\b(shift(?:ed|ing)?|pivot(?:ed|ing)?|transition(?:ed|ing)?|moved)\b"
    r"[^.\n]{0,60}\b(from|away from|toward|towards|into)\b",
    re.I,
)
_SHIFT_DENIAL = re.compile(
    r"\b(no (?:major |significant |real )?(?:shift|pivot|change)|"
    r"has not (?:shifted|pivoted|changed)|remained consistent|consistent throughout|"
    r"little (?:change|shift)|unchanged|steady focus)\b",
    re.I,
)

_COVERAGE_PATTERNS = {
    "role": r"engineer|developer|scientist|researcher|student|analyst|architect",
    "domain": r"machine learning|data|web|backend|frontend|devops|mobile|\bml\b|\bai\b",
    "languages": r"python|javascript|typescript|java|go|rust|swift|jupyter|ruby|php",
    "frameworks": r"framework|librar(y|ies)|stack|tooling|dependenc\w+",
    "projects": r"project|repositor\w+|notable|stands out|flagship",
    "activity": r"activ(e|ity)|cadence|bursts?|dormant|recent|pushe?s?",
    "collaboration": r"solo|alone|collaborat\w+|contribut\w+|pull request|team",
    "trajectory": r"over time|trajector\w+|early|later|evolv\w+|progress\w*|shift\w*",
}
_COVERAGE = {name: re.compile(p, re.I) for name, p in _COVERAGE_PATTERNS.items()}


@dataclass
class Result:
    cited: list[str] = field(default_factory=list)
    hallucinated: list[str] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)
    coverage: dict[str, bool] = field(default_factory=dict)
    has_level: bool = False
    has_level_rationale: bool = False
    has_confidence_note: bool = False
    claims_shift: bool = False
    denies_shift: bool = False
    failures: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures

    @property
    def coverage_score(self) -> str:
        return f"{sum(self.coverage.values())}/{len(self.coverage)}"


def _looks_like_a_repo(token: str) -> bool:
    if token.lower() in _NOT_REPOS or " " in token:
        return False
    return bool(re.fullmatch(r"[\w.\-]+(?:/[\w.\-]+)?", token))


def citations(markdown: str, real_repos: list[str]) -> tuple[list[str], list[str], list[str]]:
    """cited, hallucinated, unmatched."""
    names = {r.split("/")[-1] for r in real_repos}
    lowered = {n.lower(): n for n in names}

    presented = set(_PROJECT_BULLET.findall(markdown))
    cited: set[str] = set()
    hallucinated: list[str] = []
    unmatched: list[str] = []

    for token in _TICKED.findall(markdown):
        token = token.strip()
        if not _looks_like_a_repo(token):
            continue
        tail = token.split("/")[-1]

        if tail.lower() in lowered:
            cited.add(lowered[tail.lower()])
            continue

        # a slash form is an unambiguous repository claim, so a miss is a
        # fabrication rather than a library name
        if "/" in token:
            hallucinated.append(token)
            continue

        # close but not equal: a mangled citation, not a different word
        near = difflib.get_close_matches(tail.lower(), lowered, n=1, cutoff=0.86)
        if near or token in presented:
            hallucinated.append(token)
        else:
            unmatched.append(token)

    # bare mentions count too, but only for names distinctive enough to not
    # collide with ordinary prose
    for name in names:
        if len(name) >= 6 and re.search(rf"\b{re.escape(name)}\b", markdown):
            cited.add(name)

    return sorted(cited), hallucinated, sorted(set(unmatched))


def score(markdown: str, real_repos: list[str], expectations: dict) -> Result:
    result = Result()
    result.cited, result.hallucinated, result.unmatched = citations(markdown, real_repos)

    result.has_level = bool(_LEVEL_WORDS.search(markdown))
    if result.has_level:
        # bounded on both sides: unbounded, any "because" later in the document
        # would make every bare level claim look justified
        at = _LEVEL_WORDS.search(markdown).start()
        window = markdown[max(0, at - 300) : at + 700]
        result.has_level_rationale = bool(_RATIONALE_CUES.search(window))

    result.has_confidence_note = bool(
        _CONFIDENCE_CUES.search(markdown) and _REPO_COUNT.search(markdown)
    )
    result.claims_shift = bool(_SHIFT_CLAIM.search(markdown))
    result.denies_shift = bool(_SHIFT_DENIAL.search(markdown))
    result.coverage = {name: bool(rx.search(markdown)) for name, rx in _COVERAGE.items()}

    # --- the gate ---
    if result.hallucinated:
        result.failures.append(f"hallucinated repos: {result.hallucinated}")

    minimum = expectations.get("min_citations", 1)
    if len(result.cited) < minimum:
        result.failures.append(f"cited {len(result.cited)} repos, wanted {minimum}")

    if not result.has_level:
        result.failures.append("no level judgement")
    elif not result.has_level_rationale:
        result.failures.append("level stated without reasoning")

    if not result.has_confidence_note:
        result.failures.append("no confidence note with a repo count")

    missing = [name for name, ok in result.coverage.items() if not ok]
    if missing:
        result.failures.append(f"not covered: {missing}")

    if expectations.get("must_not_claim_shift") and result.claims_shift and not result.denies_shift:
        result.failures.append("claimed a focus shift where there is none")

    if expectations.get("expect_shift") and not result.claims_shift:
        result.failures.append("missed a real focus shift")

    return result
