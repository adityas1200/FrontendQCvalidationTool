import { createClient } from "https://esm.sh/@supabase/supabase-js@2";

const SUPABASE_URL = Deno.env.get("SUPABASE_URL");
const SUPABASE_ANON_KEY = Deno.env.get("SUPABASE_ANON_KEY");
const ACCESS_TOKEN = Deno.env.get("SUPABASE_ACCESS_TOKEN");
if (!SUPABASE_URL || !SUPABASE_ANON_KEY || !ACCESS_TOKEN) {
  console.error("missing SUPABASE_URL / SUPABASE_ANON_KEY / SUPABASE_ACCESS_TOKEN");
  Deno.exit(1);
}

const sb = createClient(SUPABASE_URL, SUPABASE_ANON_KEY, {
  global: { headers: { Authorization: `Bearer ${ACCESS_TOKEN}` } },
});

function patchCode(code) {
  let out = code.split("2026-12-03.4").join("2026-12-03.5");

  const scoreOld =
    "if (saved && (saved === s || s.contains(saved) || saved.contains(s))) { sc += 40; why.push('worked-before'); }\n" +
    "      const score = Math.round(sc - d / 4);";
  const scoreNew =
    "if (saved && (saved === s || s.contains(saved) || saved.contains(s))) { sc += 40; why.push('worked-before'); }\n" +
    "      if (ckey(label) === 'territory') {\n" +
    "        const cls = String(s.className && s.className.baseVal !== undefined ? s.className.baseVal : (s.className || ''));\n" +
    "        const isMulti = /\\bmulti\\b/i.test(cls) || !!(s.querySelector && s.querySelector('.isICS, [class*=\"isICS\"]'));\n" +
    "        if (how === 'beside' && !isMulti) { sc += 50; why.push('territory-beside-single'); }\n" +
    "        if (isMulti) { sc -= 40; why.push('territory-multi'); }\n" +
    "      }\n" +
    "      const score = Math.round(sc - d / 4);";
  if (!out.includes(scoreOld)) throw new Error("score block not found");
  if (out.split(scoreOld).length - 1 !== 1) throw new Error("score block count " + (out.split(scoreOld).length - 1));
  out = out.replace(scoreOld, scoreNew);

  const settleA =
    "if (r.via !== 'already-set' && ['Area', 'Region'].indexOf(label) !== -1 && kids.length) {\n" +
    "        await closeAllLists();\n" +
    "        const st = await settleFilters(kids, 8000);\n" +
    "        log('FILTER ' + label + ' changed - waited for ' + kids.join(', ') + ' to update', { ms: st.ms, now: st.values });\n" +
    "      }";
  const settleB =
    "if (r.via !== 'already-set' && ['Area', 'Region'].indexOf(label) !== -1 && kids.length) {\n" +
    "        const st = await settleFilters(kids, 8000);\n" +
    "        log('FILTER ' + label + ' changed - waited for ' + kids.join(', ') + ' to update', { ms: st.ms, now: st.values });\n" +
    "      }";
  const settleNew =
    "if (r.via !== 'already-set' && ['Area', 'Region'].indexOf(label) !== -1 && kids.length) {\n" +
    "        await closeAllLists();\n" +
    "        if (label === 'Region' && kids.indexOf('Territory') !== -1) {\n" +
    "          const wantTerr = String(filters['Territory'] != null ? filters['Territory'] : 'Total');\n" +
    "          const cap = Math.max(0, Math.min(30000, leftMs() - 25000));\n" +
    "          const t0 = Date.now();\n" +
    "          let last = null, sameN = 0, ready = null;\n" +
    "          while (Date.now() - t0 < cap && leftMs() > 25000) {\n" +
    "            const b = await bindFilter('Territory');\n" +
    "            const shown = b && !b.error && !b.__error ? b.value : null;\n" +
    "            const cls = String((b && b.dropdown) || '');\n" +
    "            const multi = /\\.multi\\b/i.test(cls);\n" +
    "            const beside = !!(b && b.found_by === 'beside');\n" +
    "            const okBind = !!(b && !b.error && !b.__error && beside && !multi && shown && same(shown, wantTerr));\n" +
    "            const key = JSON.stringify({ x: b && b.dropdown_xpath, shown: shown, multi: multi, beside: beside });\n" +
    "            sameN = (okBind && key === last) ? sameN + 1 : 0;\n" +
    "            last = key;\n" +
    "            ready = { bind: b, shown: shown, multi: multi, beside: beside, ms: Date.now() - t0 };\n" +
    "            if (sameN >= 2) break;\n" +
    "            await sleep(400);\n" +
    "          }\n" +
    "          log('FILTER Region changed - waited for Territory beside-single ' + wantTerr, { ms: ready && ready.ms, shown: ready && ready.shown, found_by: ready && ready.bind && ready.bind.found_by, multi: ready && ready.multi, dropdown: ready && ready.bind && ready.bind.dropdown, stable: sameN >= 2, cap_ms: cap });\n" +
    "          delete LOCATED['Territory'];\n" +
    "        } else {\n" +
    "          const st = await settleFilters(kids, Math.max(0, Math.min(8000, leftMs() - 25000)));\n" +
    "          log('FILTER ' + label + ' changed - waited for ' + kids.join(', ') + ' to update', { ms: st.ms, now: st.values });\n" +
    "        }\n" +
    "      }";
  if (out.includes(settleA)) out = out.replace(settleA, settleNew);
  else if (out.includes(settleB)) out = out.replace(settleB, settleNew);
  else throw new Error("settle block not found");

  const innerOld =
    "const selectFilterInner = async (label, wanted, before) => {\n" +
    "    if (before && same(before, wanted)) return { ok: true, requested: wanted, verified: before, via: 'already-set', attempts: 0 };\n" +
    "    const steps = [];\n" +
    "    let res = null;\n" +
    "    for (let attempt = 1; attempt <= 2; attempt++) {\n" +
    "      if (attempt === 2 && leftMs() < 25000) { log('FILTER ' + label + ': no time left for a retry'); break; }\n" +
    "      res = await selectOnce(label, wanted);\n" +
    "      if (res.step) steps.push(res.step);\n" +
    "      if (res.ok) {\n" +
    "        const out = { ok: true, requested: wanted, verified: res.step.read_back, via: res.step.style || 'native-select', attempts: attempt, steps };\n" +
    "        if (res.step.find) out.found_by = res.step.find.via + (res.step.find.how ? ' (' + res.step.find.how + ')' : '');\n" +
    "        if (res.step.like_selected) out.like_match = res.step.like_selected;\n" +
    "        return out;\n" +
    "      }\n" +
    "      await closeAllLists();\n" +
    "      const now = await readFilter(label);\n" +
    "      if (now && same(now, wanted)) return { ok: true, requested: wanted, verified: now, via: 'selected (confirmed after the list closed)', attempts: attempt, steps };\n" +
    "      if (/LABEL_NOT_FOUND|NO_DROPDOWN/.test(res.error || '')) break;\n" +
    "      if (res.error === 'DROPDOWN_DID_NOT_OPEN' && ZOOM_MODE === 'css') await viewUnfit('the ' + label + ' dropdown did not open');\n" +
    "    }\n" +
    "    return { ok: false, requested: wanted, actual: await readFilter(label), error: res && res.error, available_options: res && res.available_options, steps };\n" +
    "  };";

  const innerNew =
    "const selectFilterInner = async (label, wanted, before) => {\n" +
    "    if (before && same(before, wanted)) return { ok: true, requested: wanted, verified: before, via: 'already-set', attempts: 0 };\n" +
    "    const steps = [];\n" +
    "    let res = null;\n" +
    "    for (let attempt = 1; attempt <= 2; attempt++) {\n" +
    "      if (attempt === 2 && leftMs() < 25000) { log('FILTER ' + label + ': no time left for a retry'); break; }\n" +
    "      const tAttempt = Date.now();\n" +
    "      if (attempt === 2 && label === 'Territory') delete LOCATED['Territory'];\n" +
    "      res = await selectOnce(label, wanted);\n" +
    "      if (res.step) steps.push(res.step);\n" +
    "      const bLog = await bindFilter(label);\n" +
    "      const clsLog = String((bLog && bLog.dropdown) || '');\n" +
    "      log('FILTER ' + label + ' attempt ' + attempt, { dropdown: bLog && bLog.dropdown, found_by: bLog && bLog.found_by, multi: /\\.multi\\b/i.test(clsLog), shown: bLog && bLog.value, elapsed_ms: Date.now() - tAttempt, ok: !!(res && res.ok), error: res && res.error });\n" +
    "      if (res.ok) {\n" +
    "        const out = { ok: true, requested: wanted, verified: res.step.read_back, via: res.step.style || 'native-select', attempts: attempt, steps };\n" +
    "        if (res.step.find) out.found_by = res.step.find.via + (res.step.find.how ? ' (' + res.step.find.how + ')' : '');\n" +
    "        if (res.step.like_selected) out.like_match = res.step.like_selected;\n" +
    "        return out;\n" +
    "      }\n" +
    "      await closeAllLists();\n" +
    "      const now = await readFilter(label);\n" +
    "      if (now && same(now, wanted)) return { ok: true, requested: wanted, verified: now, via: 'selected (confirmed after the list closed)', attempts: attempt, steps };\n" +
    "      if (/LABEL_NOT_FOUND|NO_DROPDOWN/.test(res.error || '')) break;\n" +
    "      if (res.error === 'DROPDOWN_DID_NOT_OPEN' && label === 'Territory' && attempt === 1) {\n" +
    "        delete LOCATED['Territory'];\n" +
    "        const reb = await bindFilter('Territory');\n" +
    "        const cls2 = String((reb && reb.dropdown) || '');\n" +
    "        log('FILTER Territory re-bind after DROPDOWN_DID_NOT_OPEN', { dropdown: reb && reb.dropdown, found_by: reb && reb.found_by, multi: /\\.multi\\b/i.test(cls2), shown: reb && reb.value, elapsed_ms: Date.now() - tAttempt });\n" +
    "        continue;\n" +
    "      }\n" +
    "    }\n" +
    "    return { ok: false, requested: wanted, actual: await readFilter(label), error: res && res.error, available_options: res && res.available_options, steps };\n" +
    "  };";

  if (!out.includes(innerOld)) throw new Error("selectFilterInner block not found");
  out = out.replace(innerOld, innerNew);

  if (out.includes("2026-12-03.4")) throw new Error("version .4 still present");
  if (!out.includes("2026-12-03.5")) throw new Error("version .5 missing");
  if (!out.includes("territory-beside-single")) throw new Error("prefer patch missing");
  if (!out.includes("waited for Territory beside-single")) throw new Error("settle patch missing");
  if (!out.includes("re-bind after DROPDOWN_DID_NOT_OPEN")) throw new Error("retry patch missing");
  if (out.includes("DROPDOWN_DID_NOT_OPEN' && ZOOM_MODE === 'css') await viewUnfit")) {
    throw new Error("viewUnfit DROPDOWN path still present");
  }
  return out;
}

const IDS = [
  "aa759662-e6a7-4e1f-a4b9-bae0e34cc796",
  "b75e3296-db54-4b97-88c0-1b0475bd0f01",
  "81051fdf-488e-489a-b601-9a7daecb126e",
  "11a37cb4-63d7-42b4-a40e-a5ed85cc4000",
];

const results = [];
for (const id of IDS) {
  const { data: row, error } = await sb.from("scripts").select("*").eq("id", id).maybeSingle();
  if (error) {
    results.push({ id, error: error.message });
    continue;
  }
  let patched;
  try {
    patched = patchCode(row.playwright_code);
  } catch (e) {
    results.push({ id, scenario_id: row.scenario_id, error: String(e.message || e) });
    continue;
  }
  const aspec = { ...(row.assertion_spec || {}) };
  const refNew = patched.split("https://mstr-prod.bayer.com").join("https://mstr-qa.bayer.com");
  aspec.__pcc_script_untested = true;
  aspec.__pcc_brand_hardening_version = "2026-12-03.5";
  aspec.__pcc_base_note = "2026-12-03.4 + Territory beside-single settle + re-bind on DROPDOWN";
  aspec.__pcc_base_script_id = id;
  aspec.__reference_playwright_code = refNew;
  aspec.__reference_generated_by = "url_swap";
  delete aspec.__pcc_backup_playwright_code_20261009;
  delete aspec.__pcc_backup_reference_playwright_code_20261009;

  const insert = {
    scenario_id: row.scenario_id,
    playwright_code: patched,
    assertion_spec: aspec,
    sql_template_id: row.sql_template_id,
    sql_filters: row.sql_filters,
    credential_profile_id: row.credential_profile_id,
    reference_credential_profile_id: row.reference_credential_profile_id,
    debug_status: "draft",
  };
  const { data: ins, error: ierr } = await sb.from("scripts").insert(insert).select("id,scenario_id,created_at").maybeSingle();
  if (ierr) {
    results.push({ id, scenario_id: row.scenario_id, error: ierr.message, code_len: patched.length });
    continue;
  }
  results.push({
    old: id,
    new_id: ins.id,
    scenario_id: ins.scenario_id,
    created_at: ins.created_at,
    code_len: patched.length,
    ref_len: refNew.length,
    ref_qa: /mstr-qa/.test(refNew),
    ver5: (patched.match(/2026-12-03\\.5/g) || []).length,
  });
}

console.log(JSON.stringify(results, null, 2));
