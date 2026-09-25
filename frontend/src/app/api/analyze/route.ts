// proxies the browser to the fastapi stream
//
// the backend already emits the ai sdk's UIMessageChunk parts, so nothing here
// reframes anything -- it forwards the body untouched. it exists so the browser
// never talks to :8000 directly, which is what keeps the github token and the
// backend url server-side and means there is no cors to configure.

import { UI_MESSAGE_STREAM_HEADERS } from "ai";

const BACKEND = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";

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
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ username: username.trim() }),
    },
  );

  if (!upstream.ok || upstream.body === null) {
    // pass the backend's own status and detail through rather than inventing one
    return new Response(await upstream.text(), {
      status: upstream.ok ? 502 : upstream.status,
      headers: {
        "content-type": upstream.headers.get("content-type") ?? "application/json",
      },
    });
  }

  return new Response(upstream.body, { headers: UI_MESSAGE_STREAM_HEADERS });
}
