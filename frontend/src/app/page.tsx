// step 5 of phase 7: prove the browser gets what curl.exe got. deliberately
// unstyled -- markdown rendering, tool status and caveat chrome come after this
// gate is green, so that a break here is the plumbing and nothing else.

"use client";

import { useChat } from "@ai-sdk/react";
import { DefaultChatTransport, isToolUIPart, getToolName } from "ai";
import { useState } from "react";

const transport = new DefaultChatTransport({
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
  const { messages, sendMessage, status, error } = useChat({ transport });
  const busy = status === "submitted" || status === "streaming";

  return (
    <main className="mx-auto max-w-3xl p-6">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (username.trim() && !busy) sendMessage({ text: username.trim() });
        }}
        className="flex gap-2"
      >
        <input
          value={username}
          onChange={(event) => setUsername(event.target.value)}
          placeholder="github username"
          className="flex-1 border px-2 py-1"
        />
        <button type="submit" disabled={busy} className="border px-3 py-1">
          Analyse
        </button>
      </form>

      <p className="mt-2 text-sm">status: {status}</p>
      {error && <p className="mt-2 text-sm">error: {error.message}</p>}

      {messages.map((message) => (
        <div key={message.id}>
          {message.parts.map((part, index) => {
            if (part.type === "text") {
              return (
                <pre key={index} className="mt-4 whitespace-pre-wrap text-sm">
                  {part.text}
                </pre>
              );
            }
            if (isToolUIPart(part)) {
              return (
                <p key={index} className="mt-1 text-xs">
                  {getToolName(part)} — {part.state}
                </p>
              );
            }
            return null;
          })}
          {message.metadata !== undefined && (
            <pre className="mt-4 text-xs">{JSON.stringify(message.metadata, null, 1)}</pre>
          )}
        </div>
      ))}
    </main>
  );
}
