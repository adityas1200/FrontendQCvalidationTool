# Plan: §7 #7 `script-agent-chat`

**Status:** APPROVED + BUILT (W1–W8).  
**Rules:** local Postgres `:55432` / `rtb` + `rtb_test` only; nothing to RDS/AWS until approved; no commit; never print secrets.  
**E8:** Agent chat button ungated in rtb after this batch.

---

## 1. Today's behaviour (file:line)

### 1.1 FE — `src/components/ScriptAgentChat.tsx`

| Piece | Location | Behaviour |
|---|---|---|
| Open | `ScenarioDetail.tsx` (ungated) | **Agent chat** enabled when `script?.id` + code; opens sheet. `onApply` → editor only |
| History load | RTB: `GET /api/v1/scripts/{id}/agent-chat`; legacy: supabase select | Thread `main` \| `reference` |
| Transport | RTB: `DefaultChatTransport` → `/api/v1/scripts/{id}/agent-chat` + `X-RTB-Request` + `credentials: "include"` | Body: `{ scriptId, code, runtimeError, target }` |
| Apply | Propose card | **Does not write DB.** User must **Save** |

### 1.2 Deno — `supabase/functions/script-agent-chat/index.ts`

| Piece | Location | Behaviour |
|---|---|---|
| Persist pre-stream | L156–165 | Upsert conversation **before** stream (user turn saved) |
| Persist complete | L292–295 `onFinish` | Save completed messages only when stream finishes |
| Abort | L304 | `req.signal.aborted` → **499** `{ error: "Stopped" }`. **No partial assistant** — user turn already saved at L165; `onFinish` skipped on abort |

### 1.3 Python endpoints

| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/scripts/{script_id}/agent-chat?target=` | Own thread only |
| POST | `/api/v1/scripts/{script_id}/agent-chat` | AI SDK UI message SSE v1; CSRF; `{error:code}` |

---

## 2. W2 — Model provider (change for Mayank if differs)

**Deno today** (`responses.ts` L12–40 + `_shared/llm.ts`):

- `createResponsesCall` → `createAnthropic({ apiKey, baseURL: anthropicV1BaseUrl(ANTHROPIC_BASE_URL) })` + `streamText`
- **Not** Anthropic public by default: `ANTHROPIC_BASE_URL` default `https://chat.int.bayer.com/anthropic` (**Magentic**)
- Model: `resolveClaudeModel()` → `CLAUDE_MODEL` / `ANTHROPIC_MODEL` / default `claude-sonnet-4.5`
- Lovable AI gateway run-id wrapper is **stubbed** (`runIdFetch.getRunId` → undefined); Python **drops Lovable-specific headers** entirely

**Python:** same `ANTHROPIC_BASE_URL` + `resolve_claude_model`. **X1:** production path uses Anthropic Messages API **`stream: true`** (`script_chat/anthropic_stream.py` → `HttpxStreamLlmTransport.stream_messages` → `tool_loop.iter_script_chat_ui_stream` → route yields each UI chunk). Tokens are **not** buffered via `call_agent` then re-emitted. Tools: multi-step loop, max **12** (`MAX_TOOL_STEPS`). **No Lovable headers.** Flag for Mayank only if ECS env differs from Deno.

---

## 3. W6 — Abort persist (Deno file:line)

| Event | Deno | Python |
|---|---|---|
| User turn | Saved pre-stream `index.ts` **L156–165** | `service.prepare_and_stream` → `save_conversation` before SSE |
| Complete | `onFinish` **L292–295** | `persist_completed(..., aborted=False)` |
| Client disconnect | No `onFinish`; user remains; **no partial assistant** | `aborted=True` → skip assistant persist; keep-alive comment every **15s** |

---

## 4. Caps (W5)

- Images ≤4 / message; ≤1 MiB each → `image_too_large` / `too_many_images`
- Stored conversation thread ≤2 MiB — trim oldest turns; insert trim note
- 20 messages/min/user; max 2 concurrent streams/user → **429** `rate_limited`

---

## 5. W8 — Questions for Mayank

1. **ALB idle timeout ≥300s** for `/api/v1/scripts/*/agent-chat` (SSE keep-alive every 15s).
2. Confirm **model/provider**: Magentic via `ANTHROPIC_BASE_URL` (no Lovable headers) — any ECS env change needed?
3. Confirm **propose-only** (no auto-save script) remains.

---

## 6. Authz / test matrix

| Case | Expected |
|---|---|
| unauth | 401 |
| no CSRF | 403 |
| unknown script | 404 |
| other user’s conversation IDOR | empty own thread |
| access_denial set | 403 |
| forged last assistant / tool-only | 400 |
| history-trust forged tool ignored | stored without HACKED |
| empty user message | 400 |
| image >1 MiB | 400 `image_too_large` |
| happy fake stream | SSE + upsert; script unchanged |
| propose stream | `tool-output-available` + proposal fields |
| rate limit | 429 |
| concurrent >2 | 429 |
| abort mid-stream | user kept; no assistant partial |

---

## 7. V1 note

Deno shared SQL refactor `deno check` green on `resolve-warehouse-sql.ts`, `run-warehouse-sql/index.ts`, `sql-filter.ts` (prerequisite before #7).
