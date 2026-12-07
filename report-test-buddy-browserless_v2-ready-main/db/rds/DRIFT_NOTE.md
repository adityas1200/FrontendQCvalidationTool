# RDS / Supabase drift notes

## Repo-only FKs, not applied to RDS

These 8 FOREIGN KEY constraints exist in repo migrations history but not in live Supabase or AWS RDS. They were removed from `05_post_load_constraints.sql` so that file matches the live count of 22.

1. `playwright_jobs_prerun_id_fkey` — `playwright_jobs(prerun_id)` → `prerun_scripts(id)` ON DELETE SET NULL
2. `playwright_jobs_scenario_id_fkey` — `playwright_jobs(scenario_id)` → `scenarios(id)` ON DELETE CASCADE
3. `prerun_scripts_report_id_fkey` — `prerun_scripts(report_id)` → `reports(id)` ON DELETE CASCADE
4. `scenario_filter_matrix_scenario_id_fkey` — `scenario_filter_matrix(scenario_id)` → `scenarios(id)` ON DELETE CASCADE
5. `scenario_versions_scenario_id_fkey` — `scenario_versions(scenario_id)` → `scenarios(id)` ON DELETE CASCADE
6. `scenarios_prerun_id_fkey` — `scenarios(prerun_id)` → `prerun_scripts(id)` ON DELETE SET NULL
7. `script_versions_scenario_id_fkey` — `script_versions(scenario_id)` → `scenarios(id)` ON DELETE CASCADE
8. `script_versions_script_id_fkey` — `script_versions(script_id)` → `scripts(id)` ON DELETE CASCADE
