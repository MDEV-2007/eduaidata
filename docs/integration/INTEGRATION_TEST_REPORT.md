# Integration test report (2026-11-20, synthetic data only)

All runs local and isolated: IlmIldizi on SQLite (`DATABASE_URL` unset, locmem cache);
EduIntelligence on PostgreSQL `eduintel_pytest` and the disposable ClickHouse on
127.0.0.1:8125. No real data, no production host, `eduintel_test` untouched (creation time
unchanged), live ClickHouse untouched (mutation count 793 before and after).

| Suite | Result |
|---|---|
| IlmIldizi `tests.test_eduexport` | 25 passed (7 new) |
| IlmIldizi full backend suite | 948 passed, 26 skipped (PostgreSQL-only) |
| IlmIldizi `makemigrations --check` | no changes |
| EduIntelligence API full suite | 181 passed, 1 skipped (e2e needs its env) |
| EduIntelligence e2e (`test_e2e_ilmildizi`, real HTTP to a local IlmIldizi of the feature branch) | 1 passed |
| ruff, ruff format, mypy (118 files), lint-imports | clean |
| Dashboard lint, tsc, web build, desktop export, npm audit (high) | clean |
| Desktop app unit tests | 32/32 |

## Coverage of required cases

| Requirement | Test(s) |
|---|---|
| Auth success / failure, stale timestamp, wrong key | IlmIldizi `test_rejects_unsigned_stale_and_wrong_key`, consumer `test_bad_signature_and_real_data_guard` |
| Permission boundaries (user and superuser sessions refused; read-only) | `test_ordinary_user_session_cannot_read_the_export`, `test_export_is_read_only` |
| Dataset / field allowlist, unknown parameters | `test_served_records_have_exactly_the_allowlisted_fields`, `test_field_outside_the_allowlist_is_never_served`, `test_unknown_query_parameters_are_rejected`; consumer contract validation |
| Pagination, incremental, deletions, invalid cursor | IlmIldizi feed tests; consumer `test_full_then_incremental_sync`, `test_deletions_feed_erases_learner_rows`, change-feed tests |
| Rate limiting | `test_rate_limit_per_key`; client `test_rate_limit_honours_retry_after_and_auth_errors_fail_at_once` |
| Schema / version mismatch | `test_missing_or_incompatible_manifest_imports_nothing`, `test_upgrade_1_4_to_1_5_waits_for_the_new_contract`, `test_every_pre_1_4_change_feed_is_refused` |
| Retry, interrupted ingestion, cursor recovery | `test_transient_errors_are_retried_with_backoff`, `test_failure_keeps_cursor_and_next_run_resumes`, scheduler recovery tests |
| Duplicates | `test_duplicates_in_a_batch_are_counted_and_loaded_once`, e2e re-sync |
| Invalid records / missing ids / timestamps | ingestion validation tests (`test_data_platform`) |
| Gate: approval flag, missing credentials, per-request guard | `test_real_source_stays_blocked_while_legal_basis_is_pending`, `test_guard_runs_before_every_request`, `test_safety_defaults_cannot_enable_real_data` |
| Tests refuse production hosts / live databases / `eduintel_test` | `test_conftest_refuses_remote_export_hosts_and_the_reserved_test_database`; ClickHouse marker guard |
| Scheduler cannot activate silently | `test_scheduler::test_disabled_by_default_and_paused` |
| Contract artefacts consistent | `test_contract_examples` (3) |

Not covered here: behaviour against the production IlmIldizi deployment (forbidden until
activation); desktop UI against a real source; clean-VM installer validation.
