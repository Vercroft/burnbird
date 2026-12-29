# Invariants

How the code must behave, one rule per line, with the test that enforces it. Loosening a rule is a reviewed decision
of its own.

## Access

- Everything a page shows about repositories, names and numbers alike, is filtered by `allowed_repositories`;
  `allowed_installations` alone never grants a view or a setting (`tests/auth/test_sessions.py`).
- Account-wide numbers, the forecast and settings need `account_access`: a personal account's own user, or a user with
  admin on every repository of an organisation's installation (`tests/auth/test_account_access.py`).
- Access fails closed: an installation never synced, not synced in the last two hours or with no repository, or a user
  it does not list, gets none (`tests/auth/test_account_access.py`).
- A foreign ID answers 404 (`tests/auth/test_sessions.py::test_a_foreign_installation_is_refused`).

## Sign-in and sessions

- `request.session` holds only Authlib's OAuth state, in the signed `__Host-burnbird_oauth` cookie; only Authlib and
  the callback touch it, and the callback clears it (`tests/auth/test_flow.py::test_every_answer_clears_the_oauth_cookie`).
- The sign-in session is the `__Host-burnbird_session` cookie; the `session` table stores only its SHA-256
  (`tests/auth/test_sessions.py::test_the_hash_alone_is_not_a_session`).
- No user access token is stored or logged; a sign-in uses it within its one request
  (`tests/auth/test_flow.py::test_no_token_verifier_or_code_reaches_a_log_or_a_row`).
- A sign-in stores everything in one transaction: a failure stores nothing
  (`tests/auth/test_flow.py::test_a_failing_list_stores_nothing_and_keeps_the_old_lists`).
- A session's device label holds only `burnbird.auth.device`'s own words and a major version; the raw `User-Agent`
  and client hints are never stored or logged
  (`tests/auth/test_device.py::test_nothing_from_the_headers_but_our_own_words_and_digits_reaches_the_label`).

## Requests and pages

- Endpoints are plain `def`. `async def` is only for a dependency that awaits the body and makes no blocking call, and
  for `/auth/login` and `/auth/callback`, whose database work runs in the thread pool (a blocking standard-library
  call in an `async def`: ruff's `ASYNC` rules in `uv run --locked ruff check`; the rest checked in review, standard
  §4.3).
- Every POST depends on `csrf_protected`: the exact site `Origin` and the session's `csrf_token`
  (`tests/auth/test_csrf.py`).
- Only the POSTs listed with their reason in `tests/test_csrf_boundary.py` are exempt; a new exemption is a reviewed
  change there (`tests/test_csrf_boundary.py::test_every_post_but_the_exempt_ones_checks_csrf`).
- One-click unsubscribe is exempt: the token in the path is its only proof, it answers 200 the same for an unknown
  token, and it can only turn email off (`tests/email/test_unsubscribe.py`).
- The email provider's webhook is exempt: its HMAC over the raw body is checked before parsing, and the route exists
  only with its key (`tests/email/test_webhook.py`).
- Every answer carries the security headers of `burnbird.security_headers`, redirects and errors included
  (`tests/test_security_headers.py`).
- Templates hold no script, inline style or event handler, and load nothing from another site
  (`tests/test_templates.py`).

## GitHub

- The App's calls go through `burnbird.github.client.GithubApp`: Actions and Metadata read only, serial and paced, a
  time limit on each, only a GET retried (`tests/github/test_client.py`).
- Installation tokens live only in `GithubApp`'s memory: never in a row, a log or an exception
  (`tests/github/test_client.py`).
- A rate limit is never waited out in a call: it raises `RateLimitedError`, and that scope sends nothing until it
  resumes (`tests/github/test_client.py::test_nothing_is_sent_in_a_paused_scope_until_it_resumes`).
- Reconciliation deletes only what GitHub's full list no longer holds, reads every page before writing, and changes
  nothing on a failure (`tests/github/test_reconcile.py`).
- The mass-deletion guard in `burnbird.github.reconcile` stays as its docstring states
  (`tests/github/test_reconcile.py::test_more_uninstalls_than_the_limit_uninstall_none` and the two empty-list tests).
- The backfill stores jobs only through `events.store_job` and never brings back a repository removed or moved during
  it (`tests/github/test_backfill.py`).
- An error puts a backfill row off, doubling up to an hour, and never drops it
  (`tests/github/test_backfill.py::test_an_error_keeps_the_row_and_backs_off_up_to_an_hour`).
- The redelivery asks for each failed delivery at most once, and never for one we refused with 400 or 413
  (`tests/github/test_redeliver.py`).
- What stays lost is re-queued for the backfill once per cause (`tests/github/test_redeliver.py`).

## Billing

- Each provider's `email_warnings` in `providers.toml` lists the only warning kinds Burnbird may email about it: those
  the provider does not send itself, as the page in its `own_warnings` describes. GitHub's list is the run-out
  forecast alone, because GitHub emails its own 90% and 100%; a missing list or an unknown kind fails the table's load
  (`tests/billing/test_providers.py::test_every_provider_lists_the_warnings_burnbird_emails`,
  `tests/billing/test_providers.py::test_github_emails_only_the_run_out_forecast`,
  `tests/billing/test_providers.py::test_an_unknown_warning_kind_is_refused`).
- The run-out pace is one rule, `burnbird.billing.forecast`'s, for the page and the email alike, both through
  `burnbird.billing.usage.allowance_state`: the last 7 full UTC days on or after the day the data is complete from,
  across the cycle start, the single busiest left out, and the mean of the rest; with fewer than 4 such days there is
  no pace and no run-out forecast (`tests/billing/test_forecast.py::test_the_busiest_day_is_left_out_of_the_pace`,
  `tests/billing/test_forecast.py::test_a_fresh_install_needs_four_full_days`,
  `tests/billing/test_forecast.py::test_the_pace_reaches_back_past_the_cycle_start`,
  `tests/billing/test_forecast.py::test_no_pace_counts_days_before_complete_from`,
  `tests/billing/test_usage.py::test_the_page_and_the_email_share_the_forecast_rule`).
- The run-out day is the first day the forecast use reaches the allowance, today included, as ran-out counts reaching
  it (`tests/billing/test_forecast.py::test_the_run_out_day_is_the_first_day_use_reaches_the_allowance`).
- The data is complete from the day after the installation, from the earlier cycle start once every repository is
  backfilled, and never before the day after Delete my data
  (`tests/billing/test_usage.py::test_complete_from_is_the_day_after_the_install_until_every_repository_is_backfilled`,
  `tests/billing/test_usage.py::test_complete_from_is_never_before_the_day_after_the_data_was_deleted`).

## Email

- An email goes only to an address a sign-in read within `retention.EMAIL_FRESHNESS`: the send checks it, not only the
  daily purge (`tests/email/test_outbox.py::test_an_address_past_its_freshness_is_not_mailed`).
- A run-out warning is checked again at send against `usage.allowance_state`, the state its email's dates and numbers
  come from: one queued for another cycle is skipped as `expired`, and one the state no longer bears out (a percentage
  now under its threshold, a run-out no longer forecast, a ran-out no longer used up) as `no_longer_true`
  (`tests/email/test_outbox.py::test_a_changed_cycle_is_skipped_as_expired`,
  `tests/email/test_outbox.py::test_a_run_out_forecast_no_longer_true_is_skipped`,
  `tests/email/test_outbox.py::test_a_percentage_warning_below_its_threshold_now_is_skipped`).
- A run-out warning has one row per kind, account, provider, cycle and recipient while its record is kept (Delete my
  data, a revoke and an uninstall delete it): the key is written once, with `ON CONFLICT DO NOTHING`
  (`tests/email/test_outbox.py::test_a_second_enqueue_of_the_same_email_is_a_no_op`,
  `tests/test_lock_order.py::test_two_runs_at_once_queue_each_warning_once`,
  `tests/email/test_warnings.py::test_a_kind_recorded_once_is_never_queued_again_in_its_cycle`).
- Of the kinds true now that may go (no row yet, or a row skipped as superseded, disabled or suspended), only the most
  severe is queued, in the order ran-out, runs-out-before-reset, used-90, used-75, and nothing is recorded for the
  others; a queued less severe row is superseded. A row blocks a less severe kind only while it is queued, sent or
  unknown; a skipped one never does (`tests/email/test_warnings.py::test_only_the_most_severe_new_warning_is_queued`,
  `tests/email/test_warnings.py::test_a_less_severe_warning_never_follows_a_more_severe_one`,
  `tests/email/test_warnings.py::test_a_skipped_more_severe_warning_does_not_block_a_less_severe_one`,
  `tests/email/test_warnings.py::test_a_less_severe_warning_follows_a_skipped_more_severe_one`,
  `tests/email/test_warnings.py::test_a_queued_less_severe_warning_is_superseded`,
  `tests/test_lock_order.py::test_two_runs_with_different_kinds_queue_one`).
- A row skipped as superseded, disabled or suspended comes back, the same row put back to queued and naming the current
  top repository and runner size, when its kind may go again; every other skipped outcome is final for the cycle, and a
  sent or unknown row never comes back
  (`tests/email/test_warnings.py::test_a_superseded_queued_warning_comes_back_when_the_more_severe_one_is_skipped`,
  `tests/email/test_warnings.py::test_a_disabled_warning_comes_back_when_the_switch_is_on_again`,
  `tests/email/test_warnings.py::test_a_final_skipped_warning_stays_final`,
  `tests/email/test_warnings.py::test_a_sent_or_unknown_warning_never_comes_back`,
  `tests/email/test_warnings.py::test_a_warning_put_back_names_the_current_top_repository`).
- A run-out warning whose installation is suspended is skipped at send as `suspended`, and comes back once the
  installation is active again and the warning still holds
  (`tests/email/test_outbox.py::test_a_warning_for_a_suspended_installation_is_skipped`,
  `tests/email/test_warnings.py::test_a_warning_skipped_while_suspended_comes_back_after`).
- A warning goes only to a user who may see the account's whole use, with an address read within
  `retention.EMAIL_FRESHNESS`, not suppressed, and warnings on; only the kinds a provider's `email_warnings` lists
  (`tests/email/test_warnings.py::test_recipients_need_access`,
  `tests/email/test_warnings.py::test_a_stale_address_gets_none`,
  `tests/email/test_warnings.py::test_a_suppressed_address_gets_none`,
  `tests/email/test_warnings.py::test_warnings_off_get_none`,
  `tests/email/test_warnings.py::test_github_queues_only_the_run_out_forecast`).
- The state is read only after the caps, so a row that waits at a cap scans no jobs under the send's locks
  (`tests/email/test_outbox.py::test_a_row_waiting_at_a_cap_does_not_read_the_state`).
- A run-out warning names its top repository only when GitHub says the recipient can read it; any other answer or
  failure leaves the name out and the email still goes
  (`tests/email/test_outbox.py::test_read_write_and_admin_name_the_repository`,
  `tests/email/test_outbox.py::test_none_404_403_500_a_timeout_and_a_rate_limit_leave_it_out`,
  `tests/email/test_outbox.py::test_the_email_is_sent_when_the_check_fails`).
- No network call is made while the send holds a lock, except the email's own POST: the repository check is made
  before the send transaction, with no transaction open
  (`tests/test_lock_order.py::test_the_repository_check_holds_no_lock`).
- GitHub is asked only about a row that may go now (past the address checks and under the caps), and its answer names
  a repository only while the row still names it
  (`tests/email/test_outbox.py::test_github_is_asked_only_about_a_row_that_may_go`,
  `tests/email/test_outbox.py::test_an_answer_names_only_the_repository_it_was_asked_about`).
- A failed check logs the outbox ID and a code, never the login or the repository's name
  (`tests/email/test_outbox.py::test_a_failed_check_logs_one_warning_without_login_or_name`).
- A GitHub run-out warning gives no amount, since included usage is money; a Blacksmith one gives whole minutes. Every
  date reads "17 November 2026 (UTC)", with month names that no locale changes
  (`tests/email/test_run_out_warning.py::test_no_amount_in_dollars`,
  `tests/email/test_run_out_warning.py::test_every_date_says_utc`,
  `tests/email/test_run_out_warning.py::test_month_names_come_from_the_fixed_list`).
- Each warning has its own draft by provider and kind; one without a draft fails, never sent in another's words
  (`tests/email/test_run_out_warning.py::test_a_warning_with_no_wording_of_its_own_is_refused`).
- An email's HTML part escapes every value, and its subject is one line
  (`tests/email/test_run_out_warning.py::test_html_escapes_every_value`,
  `tests/email/test_run_out_warning.py::test_no_subject_holds_a_line_break`).

## Stored data and deletion

- Every path that locks more than one repository goes through `retention.lock_repositories`, in ID order
  (`tests/test_lock_order.py`).
- The hourly queueing of run-out warnings locks its task row, the account FOR KEY SHARE, the recipients' user rows FOR
  SHARE in ID order, then outbox rows; FOR SHARE makes Delete my data wait at the user row, and FOR KEY SHARE makes an
  uninstall wait at the account, before either locks outbox rows
  (`tests/test_lock_order.py::test_a_delete_my_data_during_a_run_does_not_deadlock`,
  `tests/test_lock_order.py::test_an_uninstall_during_a_run_does_not_deadlock`).
- A run never waits on a row being sent: a queued less severe row the sender holds is left alone, and if the sender
  leaves it queued, its next send skips it as superseded, never after the more severe warning
  (`tests/test_lock_order.py::test_a_run_does_not_wait_for_a_warning_being_sent`,
  `tests/email/test_outbox.py::test_a_less_severe_warning_is_not_sent_after_a_more_severe_one`).
- Every time limit on stored data is a purge in `retention.run_purges`, tested with a row just past it and one just
  inside it (`tests/test_retention.py`).
- No job from before Delete my data is ever stored again
  (`tests/github/test_events.py::test_a_job_created_before_its_account_s_data_was_deleted_is_never_stored_again`,
  `tests/github/test_backfill.py::test_a_backfill_never_starts_before_the_account_s_data_was_deleted`).
- Consent rows are append-only: a choice changes `email_preference` and adds a consent row, never updating or deleting
  one, except when the user's data is deleted (`tests/email/test_preferences.py`).
- A user's default choices are written once, with their first address, and never reset
  (`tests/email/test_preferences.py::test_defaults_never_reset_a_choice_the_user_made`).
- A changed `email/consent.txt` is a new version by itself
  (`tests/email/test_consent.py::test_the_version_is_the_start_of_the_wording_s_sha256`).
- The email webhook and the warnings switch lock the user row first, then the address, then the choices
  (`tests/test_lock_order.py::test_a_complaint_and_the_switch_turned_on`,
  `tests/test_lock_order.py::test_a_complaint_about_an_old_address_and_delete_my_data`).
- A complaint about an email acts once: a replay changes nothing, even after the user turned warnings on again
  (`tests/email/test_webhook.py::test_a_replayed_complaint_after_the_user_turned_warnings_on_changes_nothing`).
- Turning warnings on with the switch lifts a complaint's pause, never a bounce's
  (`tests/account/test_you.py::test_turning_warnings_on_after_a_complaint_lifts_its_pause`,
  `tests/account/test_you.py::test_turning_warnings_on_never_lifts_a_bounce`).
- An email address never reaches a log line, an exception or a test's committed text
  (`tests/auth/test_email.py::test_the_address_never_reaches_a_log`, `tests/test_logs.py`).
- No request URL reaches a log: a URL to GitHub names accounts, repositories and users, so the HTTP client logs only
  warnings (`tests/test_logs.py::test_the_http_client_never_logs_a_request_line_even_at_debug`).

## Configuration

- The site's origin (`BURNBIRD_BASE_URL`) is `https://<host>` with no path, and the client ID
  (`BURNBIRD_GITHUB_CLIENT_ID`) is also the App JWT's issuer; both come from the environment
  (`tests/auth/test_config.py`).
- The database URL comes only from the environment, never from a file. The tests use only `burnbird_test`, or
  `burnbird_test_gw<number>` made for one pytest-xdist worker and dropped after it (`tests/test_database_guard.py`).

- Run-out warnings run only with `BURNBIRD_RUN_OUT_WARNINGS=on`; unset is off and any other value stops the start. Off
  also stops the warnings already queued: each is skipped as `disabled` instead of sent, and comes back once it is on
  (`tests/email/test_config.py::test_the_switch_is_off_unless_set_to_on`,
  `tests/email/test_config.py::test_an_invalid_switch_value_fails_at_start`,
  `tests/email/test_outbox.py::test_warnings_off_skips_a_queued_warning_as_disabled`,
  `tests/email/test_outbox.py::test_the_switch_works_both_ways`).

## Repository

- No tracked file holds an email or IP address that is not on `tests/test_public_text.py`'s allowlist.
- A schema change is a new migration, never an edit to a merged one
  (`tests/test_migration.py::test_the_models_match_the_migrated_schema`).
- A migration after 0010 takes no long lock, rewrites no table and breaks no running code, or holds a listed exception
  with its reason (`tests/test_migration_safety.py::test_every_migration_after_0010_is_safe`).
- Each migration runs in its own transaction and gives up on a lock after `burnbird.migrations.LOCK_TIMEOUT`; only
  `concurrent_index` waits longer
  (`tests/test_migration_safety.py::test_a_locked_table_stops_only_its_own_migration`,
  `tests/test_migration_safety.py::test_a_concurrent_index_outwaits_the_normal_limits`).
- Every workflow image is pinned as `name:tag@sha256:<digest>`, written once and classified (`tests/test_images.py`).
- Every action is pinned by full commit SHA (zizmor's `unpinned-uses` audit, a hook that Repository checks runs), with
  its release in a comment and at least 7 days old (checked in review, standard §4.3).
- Python packages are pinned exactly and locked; uv refuses versions under 7 days old and source builds
  (`uv lock --check`, the dependency-age job).
- A suppression names one rule with a reason and is listed in `.suppressions` (`scripts/check-suppressions.sh`).
