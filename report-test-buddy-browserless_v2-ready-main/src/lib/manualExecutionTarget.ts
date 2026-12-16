export function createManualExecutionTarget(scenarioId: string) {
  let settled = false;
  let complete: (runId: string | null) => void = () => {};
  const savedRun = new Promise<string | null>((resolve) => {
    complete = (runId) => {
      if (settled) return;
      settled = true;
      resolve(runId);
    };
  });
  return {
    scenarioId,
    savedRun,
    complete,
    /** True after the first complete() — used to avoid a settled-null blocking latest lookup. */
    isSettled: () => settled,
  };
}

export async function requireSavedRun(target: Promise<string | null>): Promise<string> {
  const runId = await target;
  if (!runId) {
    throw new Error(
      "No Actual (main) run to attach Expected values to. Run Test script headless/headed first, then run Reference.",
    );
  }
  return runId;
}