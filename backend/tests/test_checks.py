# the eval scoring. everything downstream trusts these, so they get tested
# harder than the harness does.

import pytest

from evals import checks

REPOS = [
    "u/fire-detection-model",
    "u/ecg-arrhythmia",
    "u/CVision",
    "u/octocat.github.io",
]

# the shape real output takes, minus whichever part a test is about
COMPLETE = """
An **ML engineer**. Primary domain: machine learning. Writes Python and Jupyter,
with scikit-learn in the dependency files.

### Notable Projects
*   `fire-detection-model`: a pipeline built from NASA FIRMS.
*   `ecg-arrhythmia`: a network written from scratch.

Active recently, works solo with no contributions elsewhere.
Over time his focus shifted from web work toward ML.

**Junior**, because the rigour exceeds coursework.

Based on 18 public repositories, 2024 to 2026. Private repositories are invisible.
"""


def score(markdown, **expectations):
    return checks.score(markdown, REPOS, expectations or {"min_citations": 1})


def test_a_complete_analysis_passes():
    assert score(COMPLETE, min_citations=2).passed


# --- citations ------------------------------------------------------------


def test_backticked_names_are_counted():
    assert set(score(COMPLETE).cited) == {"fire-detection-model", "ecg-arrhythmia"}


def test_owner_slash_name_counts_as_the_repo():
    r = score("Look at `u/CVision` and 18 public repositories, private ones invisible.")
    assert "CVision" in r.cited


def test_a_bare_mention_counts_when_the_name_is_distinctive():
    r = score("His fire-detection-model work is the strongest thing here.")
    assert "fire-detection-model" in r.cited


def test_a_short_name_is_not_matched_bare():
    # too collision-prone with ordinary prose to count without ticks
    assert "Cap" not in checks.score("we cap the pool size", ["u/Cap"], {}).cited


def test_a_bare_mention_ignores_case():
    # the repo is `fastapi`, the prose writes **FastAPI:** in bold rather than
    # ticks. matching case-sensitively scored tiangolo at one citation.
    cited = checks.score("He wrote **FastAPI:** a web framework", ["u/fastapi"], {}).cited
    assert "fastapi" in cited


# --- hallucination, the hard fail ----------------------------------------


def test_a_fabricated_owner_slash_name_is_a_hallucination():
    r = score("He wrote `u/does-not-exist`.")
    assert r.hallucinated == ["u/does-not-exist"]
    assert not r.passed


def test_a_fabricated_project_bullet_is_a_hallucination():
    r = score("### Projects\n*   `neural-net-from-scratch`: a network he built.")
    assert r.hallucinated == ["neural-net-from-scratch"]


def test_a_near_miss_is_a_mangled_citation_not_a_new_word():
    r = score("He wrote `fire-detection-modell`.")
    assert r.hallucinated == ["fire-detection-modell"]


def test_library_names_are_not_hallucinations():
    # the check must not punish the model for naming its dependencies
    r = score("Built with `scikit-learn`, `eslint-plugin-unicorn` and `numpy`.")
    assert r.hallucinated == []
    assert set(r.unmatched) == {"scikit-learn", "eslint-plugin-unicorn", "numpy"}


def test_dependency_filenames_are_never_repo_claims():
    r = score("He ships `pyproject.toml` and `requirements.txt`.")
    assert r.hallucinated == []
    assert r.unmatched == []


def test_hallucination_fails_the_run_even_when_everything_else_is_right():
    r = checks.score(COMPLETE + "\nAlso `u/invented-repo`.", REPOS, {"min_citations": 2})
    assert not r.passed
    assert any("hallucinated" in f for f in r.failures)


# --- level ----------------------------------------------------------------


def test_a_level_with_reasoning_passes():
    r = score(COMPLETE, min_citations=2)
    assert r.has_level and r.has_level_rationale


def test_a_bare_level_fails():
    bare = COMPLETE.replace("**Junior**, because the rigour exceeds coursework.", "**Junior**.")
    r = checks.score(bare, REPOS, {"min_citations": 2})
    assert r.has_level
    assert not r.has_level_rationale
    assert "level stated without reasoning" in r.failures


@pytest.mark.parametrize("said, reasoned", [
    ("**Level: Staff.** His level is evidenced by the tools he maintains.", True),
    ("I would classify him as **Principal**. This is based on the scale of his work.", True),
    # what a project is built on is not why somebody holds a level
    ("**Senior**. He wrote a parser based on Rust.", False),
    ("**Senior**. This assessment is based on public repositories.", False),
])
def test_a_reason_is_read_from_how_it_is_said(said, reasoned):
    assert checks.score(said, REPOS, {}).has_level_rationale is reasoned


def test_reasoning_far_from_the_claim_does_not_count():
    far = "**Senior**.\n" + ("filler sentence. " * 120) + "because he is experienced."
    assert not checks.score(far, REPOS, {}).has_level_rationale


def test_declining_to_level_with_a_reason_is_an_answer():
    # octocat is not a person; saying so beats inventing a seniority
    declined = COMPLETE.replace(
        "**Junior**, because the rigour exceeds coursework.",
        "I cannot assign an engineering level to this account, because it does "
        "not represent personal engineering work.",
    )
    r = checks.score(declined, REPOS, {"min_citations": 2})
    assert r.declined_level
    assert r.has_level and r.has_level_rationale
    assert r.passed


def test_saying_nothing_about_level_still_fails():
    silent = COMPLETE.replace("**Junior**, because the rigour exceeds coursework.", "")
    r = checks.score(silent, REPOS, {"min_citations": 2})
    assert "no level judgement" in r.failures


# --- confidence note ------------------------------------------------------


def test_the_confidence_note_needs_a_count_and_the_caveat():
    assert score(COMPLETE, min_citations=2).has_confidence_note


@pytest.mark.parametrize("without", [
    "Based on 18 public repositories, 2024 to 2026. ",
    "Private repositories are invisible.",
])
def test_half_a_confidence_note_is_not_one(without):
    r = checks.score(COMPLETE.replace(without, ""), REPOS, {"min_citations": 2})
    assert not r.has_confidence_note


# --- trajectory -----------------------------------------------------------


def test_a_shift_claim_is_detected():
    assert score(COMPLETE).claims_shift


def test_a_shift_denial_is_detected_and_covers_trajectory():
    denied = COMPLETE.replace(
        "Over time his focus shifted from web work toward ML.",
        "There has been no meaningful shift in direction.",
    )
    r = checks.score(denied, REPOS, {"min_citations": 2})
    assert r.denies_shift
    assert r.coverage["trajectory"]
    assert r.passed


def test_expect_shift_fails_when_none_is_claimed():
    flat = COMPLETE.replace(
        "Over time his focus shifted from web work toward ML.", "")
    r = checks.score(flat, REPOS, {"min_citations": 2, "expect_shift": True})
    assert "missed a real focus shift" in r.failures


def test_must_not_claim_shift_fails_when_one_is_invented():
    r = checks.score(COMPLETE, REPOS, {"min_citations": 2, "must_not_claim_shift": True})
    assert "claimed a focus shift where there is none" in r.failures


def test_a_denial_satisfies_must_not_claim_shift():
    denied = COMPLETE + "\nThere has been no meaningful change over the decade."
    r = checks.score(denied, REPOS, {"min_citations": 2, "must_not_claim_shift": True})
    assert r.passed


# --- coverage -------------------------------------------------------------


def test_domain_is_satisfied_by_stating_one_not_by_naming_mine():
    # enumerating domains failed on sindresorhus, whose answer was "developer
    # tooling". the check asks whether a domain was stated at all.
    tooling = COMPLETE.replace(
        "Primary domain: machine learning.",
        "Primary domain: developer tooling and CLI utilities.",
    )
    assert checks.score(tooling, REPOS, {"min_citations": 2}).coverage["domain"]


@pytest.mark.parametrize("said, covered", [
    ("His activity is predominantly solitary.", True),
    ("A consistent pattern of managing PRs every day.", True),
    # the name of one of tiangolo's tools, which says nothing about working with others
    ("He wrote `pr-push` to automate his releases.", False),
])
def test_collaboration_is_read_from_how_people_say_it(said, covered):
    assert checks.score(said, REPOS, {}).coverage["collaboration"] is covered


def test_missing_coverage_is_named_in_the_failure():
    r = checks.score("`fire-detection-model` and `ecg-arrhythmia`.", REPOS, {})
    missing = next(f for f in r.failures if f.startswith("not covered"))
    assert "activity" in missing


def test_coverage_score_reads_as_a_fraction():
    assert score(COMPLETE, min_citations=2).coverage_score == "8/8"


# --- min_citations --------------------------------------------------------


def test_too_few_citations_fails_with_the_numbers():
    r = checks.score(COMPLETE, REPOS, {"min_citations": 5})
    assert "cited 2 repos, wanted 5" in r.failures


def test_empty_output_fails_everything_without_crashing():
    r = checks.score("", REPOS, {"min_citations": 1})
    assert not r.passed
    assert len(r.failures) >= 3
