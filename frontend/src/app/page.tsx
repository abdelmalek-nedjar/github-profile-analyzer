"use client";

import { useChat } from "@ai-sdk/react";
import { DefaultChatTransport, getToolName, isToolUIPart, type UIMessage } from "ai";
import { Streamdown } from "streamdown";
import { useState } from "react";
import { detail, label } from "./evidence";
import { copyFor, type Failure } from "./failures";

type Totals = {
  username?: string;
  llm_calls?: number;
  cost_usd?: number | null;
  tools_called?: string[];
};

// a failure the backend recognises arrives as data rather than as an error, so
// the stream finishes cleanly and the evidence already drawn stays on screen
type Analysis = UIMessage<Totals, { failure: Failure }>;

const EXAMPLES = [
  { login: "sindresorhus", why: "~1000 repositories" },
  { login: "karpathy", why: "a fifteen-year arc" },
  { login: "octocat", why: "almost nothing" },
];

const transport = new DefaultChatTransport<Analysis>({
  api: "/api/analyze",
  // the backend analyses a username, it does not hold a conversation, so the
  // chat history is collapsed to the one field it wants
  prepareSendMessagesRequest: ({ messages }) => {
    const last = messages[messages.length - 1];
    const text = last?.parts.find((part) => part.type === "text");
    return { body: { username: text?.type === "text" ? text.text.trim() : "" } };
  },
});

export default function Home() {
  const [username, setUsername] = useState("");
  const { messages, sendMessage, status, error } = useChat<Analysis>({ transport });
  const busy = status === "submitted" || status === "streaming";

  // the last message, not the last assistant one: on a second lookup the user
  // message lands first, and findLast would keep showing the previous person
  const latest = messages[messages.length - 1];
  const answer = latest?.role === "assistant" ? latest : undefined;
  const evidence = (answer?.parts ?? []).filter(isToolUIPart);
  const analysis = (answer?.parts ?? [])
    .filter((part) => part.type === "text")
    .map((part) => part.text)
    .join("");
  const totals = answer?.metadata ?? {};
  const failure = (answer?.parts ?? []).find((part) => part.type === "data-failure");
  const started = busy || evidence.length > 0 || analysis !== "";

  return (
    <div className="min-h-screen pb-20">
      <header className="mx-auto max-w-6xl px-6 pt-10 sm:pt-16">
        {/* the name sits in the eyebrow rather than above the headline: the
            thesis is the largest thing on the page, and a wordmark competing
            with it would say the product matters more than the claim */}
        <p className="font-mono text-[0.6875rem] uppercase tracking-[0.14em] text-[#5b6472]">
          <span className="text-ink">RepoLens</span>
          <span aria-hidden="true"> &middot; </span>
          Public evidence only
        </p>
        <div className="mt-3 flex flex-col gap-6 sm:flex-row sm:items-end sm:justify-between">
          <h1 className="max-w-md font-display text-4xl font-medium leading-[1.05] tracking-[-0.03em] sm:text-5xl">
            Read someone&rsquo;s public work.
          </h1>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              if (username.trim() && !busy) sendMessage({ text: username.trim() });
            }}
            className="flex w-full max-w-sm items-stretch border border-ink/25 bg-white"
          >
            <label htmlFor="username" className="sr-only">
              GitHub username
            </label>
            <input
              id="username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              placeholder="github username"
              autoComplete="off"
              spellCheck={false}
              className="min-w-0 flex-1 bg-transparent px-3 py-2.5 font-mono text-sm outline-none placeholder:text-[#8d94a0]"
            />
            <button
              type="submit"
              disabled={busy || username.trim() === ""}
              className="bg-plate px-5 font-mono text-xs uppercase tracking-widest text-plate-ink transition-opacity disabled:opacity-40"
            >
              {busy ? "Reading" : "Read"}
            </button>
          </form>
        </div>
      </header>

      <main className="mx-auto mt-10 grid max-w-6xl gap-px px-6 sm:mt-14 lg:grid-cols-[17rem_1fr] lg:gap-10">
        {/* the plate: what was looked at, in the order it was looked at */}
        <aside className="lg:sticky lg:top-10 lg:self-start">
          <div className="bg-plate px-5 py-5 text-plate-ink">
            <p className="font-mono text-[0.625rem] uppercase tracking-[0.14em] text-plate-ink/55">
              Evidence gathered
            </p>
            {evidence.length === 0 ? (
              <p className="mt-3 font-mono text-xs leading-relaxed text-plate-ink/55">
                {started ? "Opening the profile…" : "Nothing read yet."}
              </p>
            ) : (
              <ol className="mt-3">
                {evidence.map((part, index) => {
                  const note = detail(part.input);
                  const failed = part.state === "output-error";
                  const done = part.state === "output-available" || failed;
                  return (
                    <li
                      key={part.toolCallId}
                      className="strike flex gap-2.5 border-t border-plate-line py-2 first:border-t-0 first:pt-0"
                    >
                      <span className="font-mono text-[0.625rem] leading-5 tabular-nums text-plate-ink/45">
                        {String(index + 1).padStart(2, "0")}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block font-mono text-xs leading-5">
                          {label(getToolName(part))}
                        </span>
                        {note && (
                          <span className="block truncate font-mono text-[0.6875rem] text-plate-ink/55">
                            {note}
                          </span>
                        )}
                      </span>
                      <span
                        className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full"
                        style={{
                          background: failed
                            ? "#d98f6a"
                            : done
                              ? "var(--plate-ink)"
                              : "transparent",
                          boxShadow: done ? "none" : "inset 0 0 0 1px var(--plate-line)",
                        }}
                        role="img"
                        aria-label={failed ? "failed" : done ? "read" : "reading"}
                      />
                    </li>
                  );
                })}
              </ol>
            )}
          </div>
        </aside>

        {/* the paper: the judgement someone actually reads */}
        <section className="mt-8 lg:mt-0">
          {/* a failure the backend named. the plate stays beside it, so you can
              see how far the read got before it stopped. */}
          {failure &&
            (() => {
              const said = copyFor(failure.data);
              return (
                <div className="max-w-lg border-l-2 border-[#b4552f] pl-4">
                  <h2 className="font-display text-xl font-medium tracking-[-0.02em]">
                    {said.heading}
                  </h2>
                  <p className="mt-1.5 leading-relaxed text-[#5b6472]">{said.body}</p>
                  <p className="mt-3 font-mono text-[0.6875rem] leading-4 text-[#8d94a0]">
                    {said.detail}
                  </p>
                  {said.retry && (
                    <button
                      type="button"
                      onClick={() => {
                        if (totals.username) sendMessage({ text: totals.username });
                      }}
                      className="mt-4 border border-ink/25 px-3 py-1.5 font-mono text-xs uppercase tracking-widest"
                    >
                      Read again
                    </button>
                  )}
                </div>
              );
            })()}

          {/* the transport itself failed, so there is no named failure to show:
              a non-200 from our own route, including its rate limit */}
          {error && !failure && (
            <div className="max-w-lg border-l-2 border-[#b4552f] pl-4">
              <h2 className="font-display text-xl font-medium tracking-[-0.02em]">
                The read did not start
              </h2>
              <p className="mt-1.5 leading-relaxed text-[#5b6472]">{error.message}</p>
            </div>
          )}

          {!started && !error && (
            <div className="max-w-lg">
              <p className="text-lg leading-relaxed text-[#5b6472]">
                Enter a GitHub username. The read names real repositories, gives its
                reasoning for the level it assigns, and states what it could not see.
              </p>
              {/* an empty screen is an invitation, and an invitation with nothing
                  to press is a wall. these three show the range: a thousand
                  repositories, a fifteen-year arc, and almost nothing at all. */}
              <p className="mt-6 font-mono text-[0.6875rem] uppercase tracking-[0.14em] text-[#8d94a0]">
                Or start with
              </p>
              <ul className="mt-2 flex flex-wrap gap-2">
                {EXAMPLES.map((example) => (
                  <li key={example.login}>
                    <button
                      type="button"
                      onClick={() => {
                        setUsername(example.login);
                        sendMessage({ text: example.login });
                      }}
                      className="border border-ink/20 px-2.5 py-1.5 text-left font-mono text-xs hover:border-ink/50"
                    >
                      {example.login}
                      <span className="ml-2 text-[#8d94a0]">{example.why}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* the dead beat: gathering takes ten to twenty seconds and the plate
              carries the liveness, so this only has to say which stage it is */}
          {busy && analysis === "" && !failure && (
            <p className="font-mono text-sm text-[#5b6472]">
              {status === "submitted"
                ? "Opening the read…"
                : evidence.length === 0
                  ? "Reading the profile…"
                  : "Gathering evidence…"}
            </p>
          )}

          {/* the stream stopped without writing anything and without saying why:
              no text, no named failure, no transport error. that is what a cut
              connection looks like from here -- the serverless function hit its
              ceiling and died mid-stream, so no finish part was ever sent. every
              other branch is false in that state, which left the column blank. */}
          {started && !busy && analysis === "" && !failure && !error && (
            <div className="max-w-lg border-l-2 border-[#b4552f] pl-4">
              <h2 className="font-display text-xl font-medium tracking-[-0.02em]">
                The read stopped before the writing
              </h2>
              <p className="mt-1.5 leading-relaxed text-[#5b6472]">
                The evidence beside this was gathered, then the connection closed
                before the analysis arrived. Reading a smaller profile usually works.
              </p>
              <button
                type="button"
                onClick={() => {
                  if (totals.username) sendMessage({ text: totals.username });
                }}
                className="mt-4 border border-ink/25 px-3 py-1.5 font-mono text-xs uppercase tracking-widest"
              >
                Read again
              </button>
            </div>
          )}

          {analysis !== "" && (
            <article className="reading max-w-2xl">
              <Streamdown animated isAnimating={status === "streaming"}>
                {analysis}
              </Streamdown>
            </article>
          )}
        </section>
      </main>

      {/* the caveat is permanent, not a dismissible notice: every read on this
          page is drawn from a partial sample and saying so is part of the answer */}
      <footer className="fixed inset-x-0 bottom-0 border-t border-ink/15 bg-paper/95 backdrop-blur">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-4 gap-y-1 px-6 py-2.5">
          <p className="font-mono text-[0.6875rem] leading-4 text-[#5b6472]">
            Public repositories only. Private and employer work is invisible here, so
            any read understates experience.
          </p>
          {totals.llm_calls !== undefined && (
            <p className="ml-auto font-mono text-[0.6875rem] leading-4 tabular-nums text-[#5b6472]">
              {totals.tools_called?.length ?? 0} lookups &middot; {totals.llm_calls} model
              calls &middot; ${(totals.cost_usd ?? 0).toFixed(4)}
            </p>
          )}
        </div>
      </footer>
    </div>
  );
}
