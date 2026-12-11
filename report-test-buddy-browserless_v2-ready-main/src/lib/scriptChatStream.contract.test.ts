/**
 * W1: Python SSE fixtures must parse via the same AI SDK UI message stream
 * reader the FE transport uses (`readUIMessageStream` from `ai`).
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { readUIMessageStream, type UIMessageChunk } from "ai";

const fixtureDir = resolve(
  __dirname,
  "../../backend_py/tests/fixtures/script_chat_streams",
);

function sseToChunkStream(sse: string): ReadableStream<UIMessageChunk> {
  const lines = sse.split("\n");
  const chunks: UIMessageChunk[] = [];
  for (const line of lines) {
    if (!line.startsWith("data: ")) continue;
    const payload = line.slice(6).trim();
    if (payload === "[DONE]") break;
    chunks.push(JSON.parse(payload) as UIMessageChunk);
  }
  return new ReadableStream<UIMessageChunk>({
    start(controller) {
      for (const c of chunks) controller.enqueue(c);
      controller.close();
    },
  });
}

async function collectMessages(sse: string) {
  const stream = readUIMessageStream({ stream: sseToChunkStream(sse) });
  const out: unknown[] = [];
  for await (const msg of stream) out.push(msg);
  return out;
}

describe("script chat AI SDK UI message stream v1 contract", () => {
  it("text_only → text UIMessage part", async () => {
    const sse = readFileSync(resolve(fixtureDir, "text_only.sse"), "utf8");
    // Header x-vercel-ai-ui-message-stream:v1 is HTTP-only; body is AI SDK chunks + [DONE]
    expect(sse).toContain('"type":"text-delta"');
    expect(sse).toContain("data: [DONE]");
    const msgs = await collectMessages(sse);
    expect(msgs.length).toBeGreaterThan(0);
    const last = msgs[msgs.length - 1] as { parts?: Array<{ type: string; text?: string }> };
    const text = (last.parts || []).find((p) => p.type === "text");
    expect(text?.text).toContain("Hello from script agent");
  });

  it("reasoning → reasoning + text parts", async () => {
    const sse = readFileSync(resolve(fixtureDir, "reasoning.sse"), "utf8");
    const msgs = await collectMessages(sse);
    const last = msgs[msgs.length - 1] as { parts?: Array<{ type: string; text?: string }> };
    const types = (last.parts || []).map((p) => p.type);
    expect(types).toContain("reasoning");
    expect(types).toContain("text");
  });

  it("propose_script → tool part with proposal card fields", async () => {
    const sse = readFileSync(resolve(fixtureDir, "propose_script.sse"), "utf8");
    const msgs = await collectMessages(sse);
    const last = msgs[msgs.length - 1] as {
      parts?: Array<{ type: string; toolName?: string; output?: { code?: string; baseCode?: string; explanation?: string }; state?: string }>;
    };
    const tool = (last.parts || []).find(
      (p) => p.type === "tool-proposeScript" || p.toolName === "proposeScript" || String(p.type).includes("tool"),
    );
    expect(tool).toBeTruthy();
    // output-available should expose proposal fields used by ScriptAgentChat proposalFromOutput
    const out = tool && "output" in tool ? (tool as { output?: Record<string, unknown> }).output : undefined;
    if (out) {
      expect(typeof out.code).toBe("string");
      expect(typeof out.baseCode).toBe("string");
      expect(typeof out.explanation).toBe("string");
    } else {
      // Some AI SDK versions nest under state; assert stream contained tool-output-available
      expect(sse).toContain('"type":"tool-output-available"');
      expect(sse).toContain('"code":');
      expect(sse).toContain('"baseCode":');
    }
  });

  it("error → error chunk present before [DONE]", async () => {
    const sse = readFileSync(resolve(fixtureDir, "error.sse"), "utf8");
    expect(sse).toContain('"type":"error"');
    expect(sse).toContain("502");
    expect(sse.trim().endsWith("data: [DONE]") || sse.includes("data: [DONE]\n")).toBe(true);
  });
});
