// proxies the browser to the fastapi stream
//
// the backend already emits the ai sdk's UIMessageChunk parts, so nothing here
// reframes anything -- it forwards the body untouched. it exists so the browser
// never talks to :8000 directly, which is what keeps the github token and the
// backend url server-side and means there is no cors to configure.

import { UI_MESSAGE_STREAM_HEADERS } from "ai";

const BACKEND = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";

// the backend has a public address of its own once deployed, and its per-caller
// cap trusts a header anyone can forge. this is what keeps the two of them the
// only pair that can talk. absent in dev, where the backend is on loopback.
const SECRET = process.env.INTERNAL_API_KEY;

// a gathering run is eight model calls and thirty to sixty seconds, which is far
// past the default a serverless platform gives a function. the platform reads
// this out of the build output; locally it means nothing.
//
// 300 because that is both the default and the maximum on vercel's hobby plan
// with fluid compute. the 60 that stood here was not a platform limit at all --
// it was us lowering one, and it cut the stream on slow reads: the function died
// before synthesis wrote a token, so nothing reached the page and no failure
// part could be sent either. the real bound is now the backend, not this line.
export const maxDuration = 300;

export async function POST(request: Request) {
  let username: unknown;
  let mode: unknown;
  try {
    ({ username, mode } = await request.json());
  } catch {
    return Response.json({ error: "expected a json body" }, { status: 400 });
  }

  if (typeof username !== "string" || username.trim() === "") {
    return Response.json({ error: "username is required" }, { status: 400 });
  }

  // the backend owns the username pattern and answers 422 on a bad one, so the
  // only check here is that there is something to send
  const upstream = await fetch(
    `${BACKEND}/analyze/stream?mode=${mode === "pipeline" ? "pipeline" : "agent"}`,
    {
      method: "POST",
      headers: {
        "content-type": "application/json",
        // the backend's socket peer is this server, so its per-caller cap can
        // only tell people apart if we pass on what we were told
        ...clientIp(request),
        ...(SECRET ? { "x-internal-key": SECRET } : {}),
      },
      body: JSON.stringify({ username: username.trim() }),
    },
  );

  if (!upstream.ok || upstream.body === null) {
    if (upstream.status === 422) {
      // validation detail is a list of json objects, and the username is the only
      // thing a person can have got wrong
      return new Response(
        "That is not a GitHub username. Use the name alone, without an @ or a link: " +
          "letters, digits and hyphens, up to 39 characters.",
        { status: 422, headers: { "content-type": "text/plain; charset=utf-8" } },
      );
    }

    // the sdk surfaces a failed response's body as the error message, so unwrap
    // fastapi's {"detail": ...} rather than showing json to a person
    const body = await upstream.text();
    return new Response(detailOf(body) ?? body, {
      status: upstream.ok ? 502 : upstream.status,
      headers: { "content-type": "text/plain; charset=utf-8" },
    });
  }

  return new Response(upstream.body, { headers: UI_MESSAGE_STREAM_HEADERS });
}

// one address under a name of our own, rather than passing the list along.
// another proxy sits between us and the backend and appends its own hop, so by
// the time x-forwarded-for arrives there, no position in it is the visitor.
// leftmost here because this is the list our own platform built, and the entry
// it put first is the browser.
function clientIp(request: Request): Record<string, string> {
  const seen =
    request.headers.get("x-forwarded-for") ?? request.headers.get("x-real-ip") ?? "";
  const client = seen.split(",")[0].trim();
  return client ? { "x-client-ip": client } : {};
}

function detailOf(body: string): string | null {
  try {
    const parsed = JSON.parse(body);
    return typeof parsed?.detail === "string" ? parsed.detail : null;
  } catch {
    return null;
  }
}
