# evals

Structural scoring of the analysis output against a fixed set of profiles.

```bash
# freeze the golden profiles once (github calls, no model calls)
CACHE_DIR=evals/fixtures CACHE_TTL_SECONDS=99999999 uv run python -m evals.freeze

# score them (model calls, ~$0.005 per analysis)
CACHE_DIR=evals/fixtures CACHE_TTL_SECONDS=99999999 uv run python -m evals.run
CACHE_DIR=evals/fixtures CACHE_TTL_SECONDS=99999999 uv run python -m evals.run \
    --both --runs 2 --save judge
```

## Fixtures are the disk cache pointed somewhere else

There is no fixture machinery. `github/cache.py` already stores every raw GitHub
payload keyed by function and arguments, so `CACHE_DIR=evals/fixtures` with a
very long TTL *is* the fixture store. The client is untouched, and every run
after the freeze is offline, deterministic and free of GitHub calls.

`freeze.py` refuses to run into a short-lived cache, because fixtures that
expire mid-sweep start silently hitting the network.

2,383 files, committed on purpose. Phase 10 added 39 of them: once the agent
is handed the pinned repositories it fetches READMEs it never used to ask for. Most of them are cached 404s
costing no bytes — they are the whole point of `cache._MISS`. Delete them and
every run refetches ~1,200 absent dependency files.

## Every profile runs more than once

Fixtures freeze GitHub. They do not freeze the model. A single run once scored
`octocat` at 0 citations and the next at 4, on identical code. Point estimates
here are noise; `--runs` exists so the report is a spread.

## The output contract, decided

PLAN.md deferred this to "after you see the first real outputs". Having read
about sixty, the ten sections split in two.

**Enforced strictly**, because trust depends on them:

- **A level judgement with its reasoning attached.** Never bare. A *reasoned
  refusal* counts — `octocat` is not a person, and the model declining to level
  it is a better answer than a forced one.
- **A confidence note** giving the repository count and stating that private
  and employer repositories are invisible.
- **A statement about trajectory**, added in phase 6. Saying the focus never
  changed counts; saying nothing does not. It was optional before — the bullet
  ended "if it has" — and it went missing on four runs across three profiles
  while the two requirements above never went missing once.
- **Every named repository must exist.** A fabricated one is a hard fail, and
  this is the only check that catches the model being confidently wrong rather
  than merely thin.

### The `swyxio/developer` catch was our bug, not the model's

Phase 5 recorded this as proof the citation check works. It half was. The check
fired correctly; the conclusion drawn from it was wrong.

`pinnedItems` returns whatever a user pinned, **including repositories they do
not own**. The GraphQL query asked for `name`, not `nameWithOwner`, so
`render_pinned` handed the model `developer` and `react` as bare names. It was
reading the evidence correctly — the evidence was wrong. Two of swyxio's five
pinned repos belong to other people, one of them a 47k-star cheatsheet.
`PinnedRepo.full_name` now derives the owner from the url, which the model
already had. Deriving it rather than adding `nameWithOwner` to the query is
deliberate: the query text is part of the cache key, so changing it would stale
all 1,923 fixtures.

The lesson worth keeping is that a check firing tells you *something* is wrong,
not *who* is wrong. Nine of the twelve defects phase 6 chased were ours: seven
check bugs, one harness bug, and this one. Only three were the model.

Both modes score 20/20 on the golden set with no hallucinations, over two runs
each -- 40 runs, 0 fabricated repository names.

Phase 10 added two more to the tally of defects that were ours. A sweep reported
18/20 and 19/20 and looked like a regression from a prompt change; both causes
were checks. `octocat` levelled itself "a **Demonstration/Maintenance
Engineer**", which carries no seniority word and so matched no vocabulary -- the
bold is now the signal, because the model emphasises the label it assigns. And
`sindresorhus` cited `[sindresorhus/got](...)`, a markdown link naming owner and
repository, which nothing read: `got` and `ky` are under the six-character
bare-name guard, and a link is neither a tick nor a bold.

Ten of fifteen defects these evals have chased were in the checks or the
harness. Read the output before the score.

**Checked as coverage, not as headings** — role, domain, languages, frameworks,
notable projects, activity, collaboration, trajectory.

No fixed heading order is required. The model invents its own structure and the
structure it invents is good: `### Level Judgement`, `### Assessment`,
`### Closing Confidence Note`. Mandating exact headings would fight that for
nothing, and a rigid ten-section form is what pushes it to *fill in* a section
it has no evidence for. Phase 6 required trajectory anyway, but as a *statement*
rather than a heading, and with saying "nothing changed" allowed.

Two vocabularies were tried and abandoned. Enumerating domains failed on
`sindresorhus`, whose answer was "developer tooling". Enumerating level labels
failed on `octocat`'s "Apprentice/Maintainer". Both checks now look for the act
— *was a domain stated*, *was a level assigned* — rather than the words.

### Asking for two figures broke the check that wanted them

The confidence note used to be a sentence, and `_REPO_COUNT` read a number
followed by the noun. Phase 10 asked for two figures instead of one, the model
answered with a labelled list — `**Public Repositories Observed**: 9`,
`- **Public repositories:** 88` — and the number moved to the other side of
the noun. Three of forty runs scored a correct and more informative note as
missing. The same sweep lost a domain to a quotation mark: `octocat` came back
*Their "domain" is exclusively the lifecycle of GitHub operations*, and
`domain is` does not match `domain" is`.

Both are the phase 6 lesson again, now for the eleventh and twelfth time:
**a check regex breaks on formatting, not on meaning.** Every prompt change
that alters the *shape* of an answer should be assumed to have broken a check
that read the old shape, and the output read before the score is believed.

## There is no "too sparse to analyse" refusal, on purpose

PLAN.md listed one as a Phase 8 error state. It was not built, because the evals
had already answered the question the other way.

`octocat` has 8 repositories, a null bio and zero public events — the sparsest
profile anyone is likely to enter. The right answer turned out to be the model
saying so plainly and declining to assign a level, and `_LEVEL_DECLINED` exists
precisely so that a reasoned refusal scores as a pass. A sparseness gate would
replace that good answer with a wall, and it would need a threshold nobody can
defend: 8 repositories is analysable, so what is the number that is not?

The honest failure states are the ones where there is genuinely nothing to say —
the account does not exist, GitHub will not answer, the provider is out of
quota. Those are classified and named. Thinness is a finding, not an error.

## What these checks cannot tell you

Whether "advanced junior engineer" is the *right* call. That is the `judgement`
field in `golden.jsonl`, it is filled in by hand, and it is why the golden set
had to be people whose work you can actually assess.

All ten are now filled. The three `known-well` entries were settled with two
runs in *each* mode rather than one, because a single run is noise -- the same
profile came back "Strong Mid-Level Engineer" once and "Advanced Junior" the
next. Across four runs each, all three hold a single band, and the ordering
between `Ala-Eddine-Mezdoud` and `yassircherdouh` reproduces every time. What
four runs establish is *reproducibility*. Whether the band matches the person
is still a human call, and each judgement says which half is which.

## The golden set

| Slot | Profile | Why |
|---|---|---|
| known-well | `Abdelmalek05`, `Ala-Eddine-Mezdoud`, `yassircherdouh` | accuracy is judgeable |
| working-dev | `saadpasta` | not a student |
| fork-heavy | `amanchadha` | 88 repos, 60 of them forks |
| prolific | `sindresorhus` | ~1000 repos: does triage pick well? |
| trajectory | `swyxio` | web → AI, visible in topics |
| trajectory-hard | `karpathy` | 15 years, the arc is in READMEs not metadata |
| long-career | `tiangolo` | picked as a negative control; see below |
| sparse | `octocat` | null bio, 0 pinned, 0 events |

**The negative-control slot is empty.** `tiangolo` was chosen on the theory that
twelve years of Python/Docker/FastAPI meant no shift. Wrong: he went from
packaging apps in Docker images to authoring FastAPI, the model found it, and a
language-only survey had missed it. A genuinely flat profile is harder to find
than it sounds, and until one is found nothing tests whether the analyser
*invents* a trajectory.

Phase 6 added a partial answer anyway: `octocat` is flat, and asked for a
trajectory it wrote "no evolution in skill or complexity", comparing
`Hello-World` from 2011 against `boysenberry-repo-1` from 2024. Required to say
something, it declined to invent. That is not a negative control — `octocat` is
sparse, not merely steady — but it is evidence the requirement did not turn
into a licence to fabricate.

## Citable means owned *or pinned*

`real_repos` was the person's own repository list, which quietly made
`tiangolo`'s best-known work uncitable: every one of his six pinned
repositories lives under `fastapi/`, not `tiangolo/`. The model named FastAPI,
SQLModel and Typer and scored two citations. Pinned repositories are rendered
in the evidence, so they are now included.

The limit this leaves: nothing detects the model calling a pinned org
repository *theirs* rather than one they founded or contributed to. The prompt
asks for the distinction; no check enforces it.

## Pinning is a preference, not just a permission

Making pinned repositories *citable* made them allowed. Nothing made them
preferred. `SELECT_SYSTEM` said "prefer repositories that are pinned" and
`agent._opening` hands them over before the loop starts, but
`SYNTHESIS_SYSTEM` — the step that actually decides which projects are notable
— mentioned pinning only as an ownership warning. A repository the person
pointed at ranked there exactly like one they pushed once and forgot.

It shows up as an omission rather than an error, so no check saw it. The
measurement that does is blunt: **how many of a person's pinned repositories
does the analysis name?** Across the 40-run sweep it was **108/176, 61%**,
and worst on the profiles with six pins — `sindresorhus` 2-3 of 6, `swyxio`
1-3 of 5. Three of `sindresorhus`'s pins were never named in any of four runs.

Synthesis now starts from the pinned list, and passing one over requires a
clause saying why. Re-measured on the same fixtures: **121/176, 69%**, pins
never named in any run down from eight to five, median citations 5 → 6 in
both modes, and four analyses carry a reservation — *"while thinner than the
others, lacking a comprehensive README, it is worth noting for..."* — where
none did before. The clause mostly moved the model to *include* the pin with
its reservation stated rather than to justify dropping it, which is the more
useful of the two.

The limits, both real. The clause is not reliable: one of four runs on a
six-pin profile still drops a pin in silence. And nothing enforces it, because
a check would have to know *which* pin was passed over — the same problem as
detecting a mis-attributed org repository above. Pinned coverage is a number to
watch after prompt changes, not a gate.
