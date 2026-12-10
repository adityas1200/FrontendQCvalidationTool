import { describe, expect, it } from "vitest";
import { executionLocksQueryEnabled } from "./useExecutionLocks";

describe("executionLocksQueryEnabled", () => {
  it("enables the query outside rtb mode (Supabase path)", () => {
    expect(executionLocksQueryEnabled(false)).toBe(true);
  });

  it("enables the query in rtb mode (RTB API path, not Supabase)", () => {
    expect(executionLocksQueryEnabled(true)).toBe(true);
  });
});