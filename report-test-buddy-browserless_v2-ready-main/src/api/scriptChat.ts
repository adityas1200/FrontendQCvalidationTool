import { apiFetch } from "@/api/client";
import type { UIMessage } from "ai";

export type ScriptChatTarget = "main" | "reference";

export function scriptAgentChatUrl(scriptId: string) {
  return `/api/v1/scripts/${scriptId}/agent-chat`;
}

export async function fetchScriptAgentChat(
  scriptId: string,
  target: ScriptChatTarget = "main",
): Promise<UIMessage[]> {
  const qs = new URLSearchParams({ target });
  const data = await apiFetch<{ messages: UIMessage[]; target: string }>(
    `${scriptAgentChatUrl(scriptId)}?${qs}`,
  );
  return Array.isArray(data.messages) ? data.messages : [];
}
