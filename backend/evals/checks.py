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
# the same claim with bold instead of ticks: **FastAPI:** or **Typer**:
_PROJECT_BOLD = re.compile(r"^\s*[*\-+]\s+\*\*([^*\n]{2,60}?)\s*:?\s*\*\*\s*:?", re.M)
# a markdown link spelling out owner/name is the least ambiguous citation there
# is, and it was the one form nothing read. sindresorhus cited
# [sindresorhus/got](...) and scored nothing for it: `got` and `ky` are under the
# bare-name guard, and a link is neither a tick nor a bold. credit only, like
# _PROJECT_BOLD -- a link that matches nothing is a rename, not an invention.
_PROJECT_LINK = re.compile(r"\[([A-Za-z0-9._-]+/[A-Za-z0-9._-]+)\]\(")
# things that are ticked constantly and are never repository claims
_NOT_REPOS = {
    "package.json", "requirements.txt", "pyproject.toml", "go.mod", "cargo.toml",
    "readme", "readme.md", "dockerfile", "makefile", ".env", "uv.lock",
}

_LEVEL_WORDS = re.compile(
    r"\b(junior|mid[- ]?level|intermediate|senior|staff|principal|lead|"
    r"entry[- ]?level|early[- ]?career|student|beginner|expert|advanced|"
    r"apprentice|novice|proficient|competent|maintainer)\b",
    re.I,
)
# the vocabulary above will always be incomplete -- the model invents its own
# labels ("Apprentice/Maintainer", "Principal-Level Open Source Maintainer").
# this catches the act of levelling regardless of what it decided to call it.
_LEVEL_STRUCTURE = re.compile(
    r"(level judgement|seniority|\bI (?:would )?(?:categorise|categorize|classify|"
    r"place|rate|assess|judge)\b[^.\n]{0,80}\blevel\b|"
    # fourth extension. octocat came back "I would categorize this account as a
    # **Demonstration/Maintenance Engineer**" -- levelling under an invented
    # label with no seniority word anywhere near it. the bold is the tell: the
    # model emphasises the label it just assigned.
    r"\bI (?:would )?(?:categorise|categorize|classify|place|rate|assess|judge)\b"
    r"[^.\n]{0,80}\*\*|"
    r"\blevel\b[^.\n]{0,20}:|"
    # a heading is the model levelling under its own invented label. third time
    # the vocabulary has been extended -- headings do not carry a colon.
    r"^#{1,6}[^\n]{0,60}\b(?:level|seniority)\b)",
    re.I | re.M,
)
# refusing to level someone, with a reason, is an answer. octocat is not a
# person, and the model saying so beats inventing a seniority for it.
_LEVEL_DECLINED = re.compile(
    r"\b(cannot|can't|will not|would not|do not|decline to|refrain from|"
    r"not (?:possible|appropriate|meaningful))\b"
    r"[^.\n]{0,70}\b(assign|assess|judge|place|rate|give)\b"
    r"[^.\n]{0,50}\b(level|seniority|rank|rating)\b",
    re.I,
)
_RATIONALE_CUES = re.compile(
    r"\b(because|reasoning|evidenced?|support\w*|suggests?|indicates?|"
    r"change my mind|demonstrat\w+|hallmark|shows?|since|"
    # not "assessment is based on", which opens the public-data caveat instead
    r"(?:this|level|judge?ment|classification) is based on|"
    r"does not represent|it is not)\b",
    re.I,
)
_CONFIDENCE_CUES = re.compile(
    r"\b(private|employer|internal|not visible|invisible|only the public)\b", re.I
)
# the count is emphasised, thousands-separated and qualified in whatever word
# the model picked, so "**1,140** public repositories" and "8 total
# repositories" both have to match as readily as "54 repositories". the second
# alternative is the label form -- "**Public Repositories Observed**: 9" and
# "- **Public repositories:** 88" put the number after the noun, which no
# amount of widening the first alternative reaches. asking for two figures is
# what moved the model to a labelled list, so the check that wanted them is
# the one the new instruction broke.
_REPO_COUNT = re.compile(
    r"\b\d[\d,]{0,6}[*_]*\s+(?:\w+\s+){0,3}repositor"
    r"|repositor\w*[^:\n]{0,30}:[*_\s]*\d",
    re.I,
)

_SHIFT_CLAIM = re.compile(
    r"\b(shift(?:ed|ing)?|pivot(?:ed|ing)?|transition(?:ed|ing)?|moved)\b"
    r"[^.\n]{0,60}\b(from|away from|toward|towards|into)\b",
    re.I,
)
_SHIFT_DENIAL = re.compile(
    r"\b(no (?:major |significant |real |meaningful )?(?:shift|pivot|change)|"
    r"has not (?:shifted|pivoted|changed)|remained consistent|consistent throughout|"
    r"little (?:change|shift)|unchanged|steady focus)\b",
    re.I,
)

# domain is checked as "did it state one", not "is it on my list". enumerating
# domains failed on sindresorhus, whose answer was "developer tooling".
_COVERAGE_PATTERNS = {
    "role": r"engineer|developer|scientist|researcher|student|analyst|architect|maintainer",
    # domain\W{0,3}is rather than "domain is": octocat came back Their
    # "domain" is exclusively the lifecycle of GitHub operations, and the
    # closing quote mark was the whole difference between covered and not
    "domain": (r"primary domain|works? (?:in|on|across)|specialis|specializ|"
               r"focus(?:ed|es)? on|domain\W{0,3}is|operates? (?:in|within)|"
               r"machine learning|web|backend|frontend|devops|mobile|tooling|"
               r"infrastructure|education|\bml\b|\bai\b"),
    "languages": r"python|javascript|typescript|java|go|rust|swift|jupyter|ruby|php|html",
    "frameworks": r"framework|librar(y|ies)|stack|tooling|dependenc\w+|boilerplate",
    "projects": r"project|repositor\w+|notable|stands out|flagship|canonical",
    "activity": r"activ(e|ity)|cadence|bursts?|dormant|recent|pushe?s?|maintenance",
    # PRs in the plural only: tiangolo has a tool called pr-push
    "collaboration": (r"solo|solitary|alone|collaborat\w+|contribut\w+|"
                      r"pull request|\bPRs\b|team"),
    "trajectory": r"over time|trajector\w+|early|later|evolv\w+|progress\w*|shift\w*|decade",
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
    declined_level: bool = False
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
    owners = {r.split("/")[0].lower() for r in real_repos}

    # ticked only: this set decides fabrications, and a bold name that matches
    # nothing is usually a rename, not an invention
    presented = set(_PROJECT_BULLET.findall(markdown))
    # ticked, bold or linked: this set only ever credits a citation
    claimed = (
        {t.strip("`* ") for t in _PROJECT_BOLD.findall(markdown)}
        | set(_PROJECT_LINK.findall(markdown))
        | presented
    )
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

        # owner/name under this person's own login is a repository claim, so a
        # miss is a fabrication. a foreign scope is usually a package instead --
        # `testing-library/jest` is npm, not a repo the model made up.
        if "/" in token:
            if token.split("/")[0].lower() in owners:
                hallucinated.append(token)
            else:
                unmatched.append(token)
            continue

        # close but not equal is a mangled citation; presented in a project
        # bullet is a fabricated project. anything else is probably a library.
        near = difflib.get_close_matches(tail.lower(), lowered, n=1, cutoff=0.86)
        if near or token in presented:
            hallucinated.append(token)
        else:
            unmatched.append(token)

    # a project bullet is a deliberate claim, so credit it whatever the
    # emphasis and without the length guard -- `typer` is five characters
    for token in claimed:
        real = lowered.get(token.split("/")[-1].lower())
        if real:
            cited.add(real)

    # bare mentions count too, but only for names distinctive enough to not
    # collide with ordinary prose. case-insensitive: the repo is `fastapi` and
    # the prose says FastAPI, which was scoring tiangolo at 1 citation.
    for name in names:
        if len(name) >= 6 and re.search(rf"\b{re.escape(name)}\b", markdown, re.I):
            cited.add(name)

    return sorted(cited), hallucinated, sorted(set(unmatched))


def score(markdown: str, real_repos: list[str], expectations: dict) -> Result:
    result = Result()
    result.cited, result.hallucinated, result.unmatched = citations(markdown, real_repos)

    declined = _LEVEL_DECLINED.search(markdown)
    result.declined_level = bool(declined)
    # every occurrence, not the first: "a highly focused Student Data Scientist"
    # opens the analysis, while the actual judgement sits under its own heading
    # several paragraphs down with the reasoning attached to it
    places = [m.start() for m in _LEVEL_WORDS.finditer(markdown)]
    places += [m.start() for m in _LEVEL_STRUCTURE.finditer(markdown)]
    if declined:
        places.insert(0, declined.start())
    result.has_level = bool(places)
    # each window is bounded on both sides: unbounded, any "because" later in
    # the document would make every bare level claim look justified
    result.has_level_rationale = any(
        _RATIONALE_CUES.search(markdown[max(0, at - 300) : at + 700]) for at in places
    )

    result.has_confidence_note = bool(
        _CONFIDENCE_CUES.search(markdown) and _REPO_COUNT.search(markdown)
    )
    result.claims_shift = bool(_SHIFT_CLAIM.search(markdown))
    result.denies_shift = bool(_SHIFT_DENIAL.search(markdown))
    result.coverage = {name: bool(rx.search(markdown)) for name, rx in _COVERAGE.items()}
    # saying the focus never changed is covering trajectory, not skipping it
    if result.denies_shift:
        result.coverage["trajectory"] = True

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
