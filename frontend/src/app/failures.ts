// what each classified failure says to the person who hit it
//
// errors do not apologise and are never vague: each one names what happened and
// whether trying again is worth their time.

export type Failure = { kind: string; message: string };

type Copy = { heading: string; body: string; retry: boolean };

const COPY: Record<string, Copy> = {
  "user-not-found": {
    heading: "No such account",
    body: "GitHub has no user by that name. Check the spelling, or the account may have been deleted.",
    retry: false,
  },
  "github-rate-limited": {
    heading: "GitHub is rate-limiting this read",
    body: "The hourly allowance is spent. It resets within the hour.",
    retry: true,
  },
  "quota-exhausted": {
    heading: "The model provider's quota is spent",
    body: "Trying again will not help until the quota resets.",
    retry: false,
  },
  "github-unavailable": {
    heading: "GitHub did not answer",
    body: "The read stopped before the evidence was complete.",
    retry: true,
  },
  "model-unavailable": {
    heading: "The model did not answer",
    body: "It failed four attempts with backoff. This is usually brief.",
    retry: true,
  },
};

const UNKNOWN: Copy = {
  heading: "The read did not finish",
  body: "Something failed that this page does not recognise.",
  retry: true,
};

export function copyFor(failure: Failure): Copy & { detail: string } {
  // the raw message is kept: it is the only thing that helps when the kind is
  // right but the cause is not what the copy assumes
  return { ...(COPY[failure.kind] ?? UNKNOWN), detail: failure.message };
}
