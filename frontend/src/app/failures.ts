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
  organisation: {
    heading: "That is an organisation",
    body: "RepoLens reads one person's work. Try somebody who contributes there.",
    retry: false,
  },
  "github-rate-limited": {
    // two limits arrive here, one hourly and one of about a minute
    heading: "GitHub is rate-limiting this read",
    body: "It limits how often this page can ask. The limit lifts within the hour.",
    retry: true,
  },
  "quota-exhausted": {
    heading: "The model provider's quota is spent",
    body: "Trying again will not help until the quota resets.",
    retry: false,
  },
  "github-unavailable": {
    // not "did not answer": a rejected token is an answer
    heading: "GitHub could not be read",
    body: "The read stopped before the evidence was complete.",
    retry: true,
  },
  "model-unavailable": {
    // no attempt count: a failure during setup is retried with backoff, one
    // mid-stream is not, and this copy cannot tell which it got
    heading: "The model did not answer",
    body: "The provider is not responding. These outages are usually brief.",
    retry: true,
  },
};

const UNKNOWN: Copy = {
  heading: "The read did not finish",
  body: "Something failed that this page does not recognise.",
  retry: true,
};

const DETAIL_LIMIT = 150;

// provider errors arrive as a chain of exception class names with the raw
// upstream body appended -- escaped json, bytes literals and all. the one useful
// sentence is inside that body, at the far end, so truncating the front keeps
// exactly the wrong half. pull the status and the provider's own words instead,
// and fall back to a trimmed head when the shape is not one we recognise.
function shorten(message: string): string {
  const flat = message.replace(/\s+/g, " ").trim();

  const said = flat.match(/"message":\s*"([^"]{10,})"/);
  const code = flat.match(/"code":\s*(\d{3})/);
  if (said) {
    return [code?.[1], said[1]].filter(Boolean).join(" — ").slice(0, DETAIL_LIMIT);
  }

  return flat.length > DETAIL_LIMIT ? flat.slice(0, DETAIL_LIMIT - 1) + "…" : flat;
}

export function copyFor(failure: Failure): Copy & { detail: string } {
  // some detail is kept: it is the only thing that helps when the kind is right
  // but the cause is not what the copy assumes
  return { ...(COPY[failure.kind] ?? UNKNOWN), detail: shorten(failure.message) };
}
