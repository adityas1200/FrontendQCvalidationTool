import {
  fetchTestsStatus,
  fetchTestsStatusCombos,
  fetchTestsStatusResultDetail,
  type TestsStatusItem,
} from "@/api/testsStatus";

const COMBO_CHUNK = 15;
const DETAIL_CHUNK = 25;

function scenarioFromItem(item: TestsStatusItem) {
  return {
    id: item.id,
    title: item.title,
    type: item.type,
    criticality: item.criticality,
    status: item.status,
    deferred: item.deferred,
    report_id: item.report_id,
    reports: item.report_id
      ? {
          id: item.report_id,
          name: item.report_name,
          workstream_id: item.workstream_id,
          workstreams: item.workstream_id
            ? { id: item.workstream_id, name: item.workstream_name }
            : null,
        }
      : null,
  };
}

export async function fetchRtbScenariosPivot(params: {
  deferred: boolean;
  workstream_id?: string;
  criticality?: string;
  status?: string;
  q?: string;
}) {
  const statusRes = await fetchTestsStatus({
    include_deferred: params.deferred,
    workstream_id: params.workstream_id,
    criticality: params.criticality !== "all" ? params.criticality : undefined,
    status: params.status !== "all" ? params.status : undefined,
    q: params.q,
    limit: 2000,
  });

  const items = statusRes.items;
  const combosById = new Map<string, Awaited<ReturnType<typeof fetchTestsStatusCombos>>>();

  for (let i = 0; i < items.length; i += COMBO_CHUNK) {
    const chunk = items.slice(i, i + COMBO_CHUNK);
    const comboResponses = await Promise.all(chunk.map((s) => fetchTestsStatusCombos(s.id)));
    chunk.forEach((s, idx) => combosById.set(s.id, comboResponses[idx]));
  }

  const detailKeys: { scenarioId: string; resultId: string }[] = [];
  for (const item of items) {
    const comboRes = combosById.get(item.id);
    for (const pair of comboRes?.combos || []) {
      if (pair.result?.id) {
        detailKeys.push({ scenarioId: item.id, resultId: pair.result.id });
      }
    }
  }

  const detailByKey = new Map<string, Awaited<ReturnType<typeof fetchTestsStatusResultDetail>>>();
  for (let i = 0; i < detailKeys.length; i += DETAIL_CHUNK) {
    const chunk = detailKeys.slice(i, i + DETAIL_CHUNK);
    const details = await Promise.all(
      chunk.map(({ scenarioId, resultId }) =>
        fetchTestsStatusResultDetail(scenarioId, resultId),
      ),
    );
    chunk.forEach((k, idx) => detailByKey.set(`${k.scenarioId}:${k.resultId}`, details[idx]));
  }

  return items.map((item) => {
    const comboRes = combosById.get(item.id);
    const comboPairs = (comboRes?.combos || []).map((pair) => ({
      label: pair.label,
      comboId: pair.comboId,
      result: pair.result?.id
        ? detailByKey.get(`${item.id}:${pair.result.id}`) ?? null
        : null,
    }));
    const withResults = comboPairs.map((p) => p.result).filter(Boolean) as NonNullable<
      (typeof comboPairs)[number]["result"]
    >[];
    const latest =
      [...withResults].sort((a, b) =>
        String(b.created_at || "").localeCompare(String(a.created_at || "")),
      )[0] || null;
    const overallStatus = comboRes?.overall_status || item.overall_status || "pending";
    return {
      scenario: scenarioFromItem(item),
      latest,
      latestAll: withResults,
      comboPairs,
      overallStatus,
    };
  });
}