"""Knowledge base backtest (Spec 013 K4, ADR 031 section 4).

Plain-English cases: knowledge-backtest-cases.md. No key, model or network:
the runner is driven with a stand-in `keeplane` command on a synthetic Git repo.
"""

import argparse
import contextlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import unittest
import unittest.mock
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from components.cli import knowledge_backtest as kb
from components.cli import log_scrub
from tests.support import select_backtest_cases as sel

ROOT = Path(__file__).resolve().parents[2]
FAKE = ROOT / "tests/support/fake_backtest_keeplane.py"
GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "T",
    "GIT_AUTHOR_EMAIL": "t@example.test",
    "GIT_COMMITTER_NAME": "T",
    "GIT_COMMITTER_EMAIL": "t@example.test",
}

# Each plain-English case in knowledge-backtest-cases.md and the tests that run it.
CASES = {
    "KBT-01": [
        "SelectionTests.test_the_most_recent_qualifying_commits_before_the_cutoff_are_chosen",
        "SelectionTests.test_fewer_cases_than_asked_for_fails_loudly",
    ],
    "KBT-02": [
        "RuleTests.test_the_scored_files_follow_the_rule",
        "SelectionTests.test_only_added_and_modified_scored_files_count",
    ],
    "KBT-03": [
        "RequirementTests.test_a_realistic_description_keeps_the_prose_and_loses_the_rest",
        "RequirementTests.test_an_untouched_template_leaves_nothing",
        "RequirementTests.test_comments_code_images_headings_and_check_lists_go_even_when_unclosed",
        "RequirementTests.test_link_text_stays_unless_it_is_a_path_and_targets_never_do",
        "RequirementTests.test_a_sentence_with_a_file_path_is_dropped_whole_but_names_stay",
        "RequirementTests.test_the_extensions_are_the_scored_ones_and_the_fixed_extra_ones",
        "RequirementTests.test_a_list_keeps_the_items_without_a_path_and_wrapped_lines_stay_whole",
        "RequirementTests.test_a_title_that_loses_every_sentence_leaves_the_description",
        "RequirementTests.test_the_runtime_expansion_sequences_are_neutralised",
        "RequirementTests.test_the_text_is_cut_at_a_sentence_end_at_2000_characters",
        "RequirementTests.test_control_characters_go_and_the_prompt_neutralises_again",
        "RequirementTests.test_every_way_a_file_path_can_appear_drops_its_sentence",
        "RequirementTests.test_ordinary_words_and_version_numbers_are_not_paths",
        "RequirementTests.test_indented_fences_and_setext_headings_go",
        "RequirementTests.test_the_title_loses_its_pull_request_number_and_leading_tags",
        "RequirementTests.test_a_text_of_nothing_but_openers_is_cleaned_in_linear_time",
        "SelectionTests.test_the_fetched_text_is_cut_before_it_is_cleaned_or_stored",
    ],
    "KBT-04": [
        "SelectionTests.test_a_case_left_with_no_text_is_dropped_and_the_next_one_taken",
        "SelectionTests.test_a_fetch_that_has_not_happened_is_asked_for_and_a_bad_one_fails",
        "SelectionTests.test_a_number_that_is_not_a_pull_request_is_dropped_and_the_next_taken",
        "SelectionTests.test_the_template_is_read_from_the_repo_at_the_cutoff",
        "RequirementTests.test_a_body_with_a_json_fence_and_bars_round_trips_through_the_cases_file",
        "WorkflowTests.test_the_plan_job_fetches_each_pull_requests_text_with_its_own_token",
    ],
    "KBT-05": ["CaseFolderTests.test_the_folder_holds_the_parent_files_and_no_history"],
    "KBT-06": [
        "RunTests.test_the_with_condition_points_outside_the_case_folder_and_hides_the_cases"
    ],
    "KBT-07": [
        "RunTests.test_without_the_knowledge_base_nothing_is_passed_and_nothing_is_found"
    ],
    "KBT-08": ["ScoreTests.test_f1_recall_and_precision"],
    "KBT-09": [
        "RunTests.test_excluded_paths_in_the_answer_are_dropped_before_scoring",
        "RunTests.test_an_answer_of_more_than_15_paths_scores_zero",
    ],
    "KBT-10": ["RunTests.test_both_conditions_are_run_and_scored_for_every_case"],
    "KBT-11": [
        "PassMarkTests.test_lower_real_cost_at_a_score_that_is_no_worse_passes",
        "PassMarkTests.test_a_tie_on_the_score_still_passes",
        "PassMarkTests.test_a_higher_real_cost_fails_naming_the_cost",
        "PassMarkTests.test_a_worse_score_fails_naming_the_score",
        "PassMarkTests.test_both_parts_failing_says_both",
        "PassMarkTests.test_the_scores_are_compared_to_three_decimals",
        "PassMarkTests.test_no_verdict_cases",
    ],
    "KBT-12": [
        "RunTests.test_questions_are_counted_once_per_call_with_their_answer_size",
        "ReportTests.test_the_report_has_a_questions_table_with_estimated_tokens",
    ],
    "KBT-13": [
        "BudgetTests.test_the_limit_is_split_after_the_build_reserve",
        "BudgetTests.test_a_limit_over_25_or_not_above_the_reserve_is_refused",
        "BudgetTests.test_the_expected_cost_is_the_last_measured_cost_with_the_cache_shares",
        "BudgetTests.test_the_build_must_stay_in_its_reserve",
        "WorkflowTests.test_the_plan_summary_states_how_the_limit_works",
        "WorkflowTests.test_the_input_text_gives_the_current_build_reserve",
    ],
    "KBT-14": [
        "RunTests.test_the_projection_stops_a_run_that_cannot_finish_inside_the_limit",
        "RunTests.test_a_run_that_can_finish_is_not_stopped_by_the_projection",
        "RunTests.test_the_25_percent_rule_still_stops_a_case_near_the_end",
        "RunTests.test_the_limit_fails_closed_when_a_cost_cannot_be_estimated",
        "RunTests.test_a_run_with_no_limit_is_refused",
        "RunTests.test_the_first_case_is_assumed_to_cost_fifty_cents_and_the_margin_is_25_percent",
        "UsageTests.test_requests_that_did_not_report_tokens_are_counted_not_refused",
    ],
    "KBT-24": [
        "UsageTests.test_the_usage_answer_gives_the_three_kinds_of_input",
        "UsageTests.test_an_older_cli_has_no_kinds_and_a_wrong_sum_has_none_either",
        "UsageTests.test_a_case_is_the_change_between_two_readings_by_kind",
        "UsageTests.test_steps_without_kinds_leave_the_case_without_kinds",
        "UsageTests.test_each_kind_is_priced_at_its_own_rate_from_the_models_row",
        "UsageTests.test_the_rates_in_the_shipped_price_list_are_read_when_it_has_them",
        "BudgetTests.test_a_model_without_a_cache_read_rate_is_refused",
        "RunTests.test_each_kind_of_input_is_kept_and_priced_at_its_own_rate",
        "RunTests.test_usage_without_the_kinds_has_no_cost_and_no_verdict",
        "RunTests.test_a_model_whose_price_row_lacks_a_cache_rate_starts_nothing",
        "ReportTests.test_the_report_shows_the_three_kinds_apart_with_the_rate_of_each",
    ],
    "KBT-25": [
        "ReportTests.test_the_totals_add_up_only_the_cases_that_ran_in_both_conditions",
        "ReportTests.test_the_pass_mark_uses_the_paired_cases_for_cost_and_score",
        "ReportTests.test_the_report_has_totals_a_per_case_table_n_and_the_pass_mark",
    ],
    "KBT-26": [
        "ReportTests.test_a_requirement_is_printed_inert",
        "ReportTests.test_every_printed_line_of_a_report_starts_with_spaces",
        "ReportTests.test_the_report_command_prints_the_report_indented",
        "WorkflowTests.test_the_report_is_printed_with_every_line_indented",
        "ReportTests.test_keeplane_knowledge_backtest_prints_the_report_indented",
    ],
    "KBT-15": [
        "BaselineTests.test_a_matching_complete_baseline_is_accepted",
        "BaselineTests.test_any_differing_field_refuses_the_baseline",
        "BaselineTests.test_an_incomplete_baseline_is_refused",
        "BaselineTests.test_the_kept_run_must_be_the_named_run_and_the_same_work",
        "BaselineTests.test_the_timeout_in_the_key_is_the_one_the_run_used",
        "BaselineTests.test_a_key_of_the_current_format_is_read_for_its_commit",
        "BaselineTests.test_earlier_paid_runs_on_the_same_cases_are_listed",
        "WorkflowTests.test_the_kept_run_must_be_this_workflow_by_hand_on_this_commit_and_repo",
        "WorkflowTests.test_the_report_job_revalidates_the_baseline_run",
    ],
    "KBT-16": [
        "RunTests.test_the_with_condition_needs_both_flags_and_a_working_server",
        "RunTests.test_an_index_built_at_another_commit_is_refused",
        "WorkflowTests.test_the_plan_job_proves_the_index_options_before_any_paid_job",
    ],
    "KBT-17": ["RunTests.test_no_secret_like_environment_variable_reaches_the_command"],
    "KBT-18": ["WorkflowTests.test_it_starts_only_by_hand_with_the_inputs"],
    "KBT-19": [
        "WorkflowTests.test_the_secret_is_named_once_in_the_first_step_and_masked",
        "WorkflowTests.test_a_single_quoted_container_script_has_no_apostrophe_inside",
        "WorkflowTests.test_every_run_script_is_valid_shell",
        "WorkflowTests.test_the_run_gets_no_key_and_no_artifact_holds_one",
    ],
    "KBT-20": ["WorkflowTests.test_the_models_outside_network_is_cut_and_proven_cut"],
    "KBT-21": [
        "WorkflowTests.test_the_target_repo_is_cloned_outside_the_workspace_with_full_blobs",
        "WorkflowTests.test_the_without_run_is_kept_for_90_days_and_can_be_reused",
        "WorkflowTests.test_the_spending_limit_is_planned_before_the_first_paid_step",
        "WorkflowTests.test_git_is_told_the_runner_owned_clone_is_safe_before_the_build_fetch",
    ],
    "KBT-22": [
        "ReportTests.test_the_report_names_the_baseline_run_and_earlier_paid_runs",
        "ReportTests.test_the_report_lists_the_requirements",
    ],
    "KBT-23": [
        "RunTests.test_failed_runs_give_no_verdict_and_show_their_exit_status",
        "RunTests.test_the_answer_is_read_only_from_the_final_text_not_tool_output",
    ],
    "KBT-27": [
        "BaselineTests.test_a_diff_of_allowed_files_only_is_accepted",
        "BaselineTests.test_a_changed_file_outside_the_allowed_set_is_refused",
        "BaselineTests.test_keeplane_py_may_only_gain_lines",
        "BaselineTests.test_a_rename_is_a_delete_and_an_add",
        "BaselineTests.test_the_refusal_names_only_the_first_few_paths",
        "BaselineTests.test_the_kept_commit_comes_from_the_run_and_must_match_the_key",
        "BaselineTests.test_an_unknown_kept_commit_is_refused",
    ],
    "KBT-28": [
        "BaselineTests.test_a_kept_commit_that_is_not_an_ancestor_is_refused",
    ],
    "KBT-29": [
        "BaselineTests.test_a_case_that_scores_prices_or_parses_differently_is_refused",
        "BaselineTests.test_a_malformed_stored_cost_or_token_count_is_refused_cleanly",
    ],
    "KBT-30": [
        "BaselineTests.test_the_knowledge_base_finder_finds_nothing_in_a_case_folder",
    ],
    "KBT-31": [
        "TimeoutTests.test_a_timed_out_case_is_priced_from_the_usage_it_recorded",
        "TimeoutTests.test_a_timed_out_case_with_no_usage_is_charged_the_dearest_case_so_far",
        "TimeoutTests.test_a_timed_out_first_case_is_charged_the_expected_cost_per_case",
        "TimeoutTests.test_a_case_stopped_by_the_harness_is_priced_the_same_way",
    ],
    "KBT-32": [
        "TimeoutTests.test_the_projection_stop_counts_the_charge",
        "TimeoutTests.test_the_job_carries_on_after_a_timeout_and_scores_no_files",
        "TimeoutTests.test_the_report_lists_a_timed_out_case_and_how_it_was_priced",
        "TimeoutTests.test_a_priced_timeout_does_not_remove_the_verdict_but_other_failures_do",
    ],
    "KBT-34": [
        "SwitchTests.test_with_both_switches_off_nothing_changes_but_trimming_is_told_to_stop",
        "SwitchTests.test_with_both_on_each_case_gets_a_cache_and_the_counts_are_kept_as_totals",
        "SwitchTests.test_the_counts_a_model_could_forge_are_kept_as_whole_numbers_only",
        "SwitchTests.test_only_the_cache_on_with_trimming_off_is_refused_and_the_results_say_which",
        "SwitchCombinationTests.test_each_allowed_combination_gives_the_cli_the_right_flags",
        "SwitchTests.test_a_pipe_in_place_of_the_stats_file_does_not_hang_the_run",
        "SwitchTests.test_a_case_that_could_not_trim_is_not_counted_as_trimmed",
        "SwitchTests.test_the_requests_of_a_case_are_the_change_in_the_usage_answer",
    ],
    "KBT-35": [
        "SwitchTests.test_the_condition_without_alone_gets_the_whole_limit_and_no_build",
        "SwitchTests.test_the_condition_without_alone_cannot_reuse_a_kept_run",
        "WorkflowTests.test_the_new_inputs_default_to_the_old_behaviour",
        "WorkflowTests.test_the_plan_checks_the_new_inputs_and_the_cli_before_any_paid_job",
    ],
    "KBT-36": [
        "CompareTests.test_the_comparison_lists_matching_and_differing_key_fields",
        "CompareTests.test_a_field_an_older_run_did_not_record_is_not_recorded_never_matching",
        "CompareTests.test_cost_by_kind_f1_and_timeouts_are_listed_for_both_runs",
        "CompareTests.test_the_comparison_is_report_only_and_prints_inert_text",
        "CompareTests.test_the_report_command_adds_the_section_from_a_kept_artifact",
        "WorkflowTests.test_the_report_job_checks_the_run_it_compares_with",
        "CompareTests.test_what_an_older_key_lacks_is_worked_out_from_its_commit_and_labelled",
        "CompareTests.test_a_kept_run_with_a_case_that_cannot_be_read_is_refused",
    ],
    "KBT-37": [
        "BaselineTests.test_a_kept_run_with_other_switches_or_relay_is_refused",
    ],
    "KBT-38": [
        "SharedCaseTests.test_two_cases_of_twenty_compare_on_the_two",
        "SharedCaseTests.test_disjoint_sets_have_nothing_to_compare_and_no_verdict",
        "SharedCaseTests.test_one_shared_case_and_an_equal_cost_is_not_above",
        "SharedCaseTests.test_the_verdict_compares_exact_decimals_not_the_rounded_text",
        "SharedCaseTests.test_a_charged_or_unpriced_shared_case_gives_no_verdict",
        "SharedCaseTests.test_cases_with_other_text_have_no_verdict",
        "SharedCaseTests.test_a_stopped_run_has_no_verdict",
        "NamedCaseTests.test_the_input_is_checked",
        "NamedCaseTests.test_a_pull_request_the_normal_choice_does_not_pick_is_refused_by_name",
        "NamedCaseTests.test_the_selection_script_refuses_a_pull_request_not_chosen",
        "NamedCaseTests.test_the_plan_counts_only_the_named_cases",
        "NamedCaseTests.test_the_run_runs_only_the_named_cases_in_order_and_says_so",
        "NamedCaseTests.test_the_set_of_cases_of_a_kept_run_is_compared_before_anything_else",
        "BaselineTests.test_a_kept_run_of_the_same_named_cases_is_reused",
        "BaselineTests.test_a_kept_run_of_other_cases_than_the_named_ones_is_refused",
        "BaselineTests.test_a_kept_run_of_every_case_is_refused_for_named_cases",
        "BaselineTests.test_the_named_cases_must_be_the_kept_files_own_say",
        "SwitchCombinationTests.test_usage_answers_give_the_trimmed_fields_and_never_stop_a_case",
        "SwitchCombinationTests.test_each_case_record_carries_the_trimmed_fields",
        "SwitchCombinationTests.test_a_kept_record_without_the_trimmed_fields_is_still_valid",
        "WorkflowTests.test_the_cases_input_is_checked_in_the_plan_and_again_in_the_case_jobs",
    ],
    "KBT-33": [
        "BaselineTests.test_a_kept_case_with_no_readable_answer_is_reused_as_stored",
        "BaselineTests.test_a_kept_run_with_a_timed_out_case_is_still_refused",
    ],
    "KBT-48": [
        "RefusedCaseTests.test_a_refused_case_is_not_run_and_the_condition_stops",
        "RefusedCaseTests.test_the_refused_case_is_in_no_mean_and_its_cost_is_counted",
        "RefusedCaseTests.test_every_refusal_status_gives_the_same",
        "RefusedCaseTests.test_a_server_error_or_a_timeout_is_still_a_scored_failure",
        "RefusedCaseTests.test_a_case_refused_in_one_condition_is_left_out_of_both_sides",
        "RefusedCaseTests.test_a_late_refusal_after_a_readable_answer_keeps_the_score",
        "RefusedCaseTests.test_a_refusal_with_no_usage_costs_nothing_and_is_not_an_unknown_cost",
        "RefusedCaseTests.test_a_kept_run_with_a_case_not_run_is_never_reused",
        "RefusedCaseTests.test_a_provider_refusal_has_the_exact_verdict_line_and_a_first_case_gives_n_a",
        "RefusedCaseTests.test_a_sign_in_expiry_and_a_model_not_allowed_are_not_provider_refusals",
        "RefusedCaseTests.test_a_refused_case_is_not_priced_as_a_timeout_or_an_unmetered_case",
        "RefusedCaseTests.test_the_comparison_with_a_kept_run_leaves_out_a_case_not_run",
    ],
    "KBT-49": [
        "RefusedCaseTests.test_the_case_log_keeps_the_status_and_none_of_the_body",
        "LogScrubTests.test_a_recorded_refusal_event_keeps_only_its_status",
        "LogScrubTests.test_any_error_key_at_any_depth_is_reduced",
        "LogScrubTests.test_the_runtimes_own_error_shape_keeps_its_status_and_none_of_its_words",
        "LogScrubTests.test_other_spellings_of_an_error_holder_are_reduced_the_same_way",
        "LogScrubTests.test_a_kept_type_is_a_plain_word_or_event",
        "LogScrubTests.test_a_multi_line_error_dump_is_not_kept",
        "LogScrubTests.test_message_only_lines_and_a_body_before_the_status_are_not_kept",
        "LogScrubTests.test_a_cut_event_and_trailing_junk_are_handled",
        "LogScrubTests.test_an_event_behind_a_prefix_is_read_as_the_event",
        "LogScrubTests.test_a_very_deep_line_does_not_crash_the_scrubber",
        "LogScrubTests.test_loose_text_is_kept_only_when_there_was_no_trouble",
        "LogScrubTests.test_the_answers_record_says_whether_the_turn_was_clean",
        "LogScrubTests.test_the_words_about_a_stop_never_come_from_a_troubled_turn",
    ],
    "KBT-50": [
        "CaseCapTests.test_the_cap_and_the_run_prices_reach_each_case_command",
        "CaseCapTests.test_a_case_stopped_at_its_cap_is_scored_priced_and_the_job_goes_on",
        "CaseCapTests.test_a_capped_case_is_named_in_the_table_and_in_its_own_section",
        "CaseCapTests.test_a_capped_case_with_no_usage_is_charged_like_a_timed_out_one",
        "CaseCapTests.test_exit_125_without_a_cap_is_an_ordinary_failure",
        "CaseCapTests.test_a_capped_case_gives_a_verdict_like_a_priced_timeout_and_says_so",
    ],
    "KBT-51": [
        "CaseCapTests.test_the_cap_is_part_of_the_kept_runs_key",
        "CaseCapTests.test_the_same_cap_spelled_differently_is_the_same_key",
        "CaseCapTests.test_results_with_different_caps_are_not_combined",
        "CaseCapTests.test_the_cap_must_be_above_zero_and_not_above_the_limit",
        "CaseCapTests.test_the_plan_counts_no_case_above_its_cap",
        "CaseCapTests.test_the_command_line_reads_the_option",
    ],
    "KBT-52": [
        "WorkflowTests.test_the_cost_cap_input_is_optional_checked_in_the_plan_and_passed_on",
    ],
    "KBT-53": [
        "BaselineTests.test_a_kept_run_with_a_case_stopped_at_the_same_cap_is_reused",
        "BaselineTests.test_a_kept_run_with_a_capped_case_is_refused_for_another_cap_or_none",
        "BaselineTests.test_a_kept_run_with_a_failed_or_timed_out_case_is_refused_under_a_cap",
        "BaselineTests.test_a_capped_case_needs_the_recorded_mark_and_a_cap_that_is_a_number",
        "BaselineTests.test_a_kept_run_of_a_connection_model_is_priced_only_by_the_list_it_is_given",
        "WorkflowTests.test_the_kept_run_is_priced_with_the_jobs_price_list",
    ],
    "KBT-54": [
        "CaseCapTests.test_a_capped_case_and_a_timed_out_one_are_counted_as_offered_the_tools",
        "CaseCapTests.test_a_case_that_used_a_knowledge_tool_is_never_counted_as_not_offered",
    ],
    "KBT-55": [
        "ReportTests.test_a_half_that_wrote_no_results_is_named_in_the_first_lines",
        "ReportTests.test_the_build_usage_still_shows_when_the_with_half_did_not_finish",
        "ReportTests.test_the_unfinished_option_reads_the_conditions",
        "WorkflowTests.test_a_half_that_did_not_finish_still_uploads_its_marker_and_the_report_goes_red",
    ],
    "KBT-47": [
        "SnapshotReadingTests.test_a_row_with_a_value_that_is_not_a_count_is_refused",
        "SnapshotReadingTests.test_the_kinds_and_an_older_snapshot_are_still_read",
        "SnapshotReadingTests.test_a_charge_that_went_down_leaves_no_provider_figure",
    ],
    "KBT-46": [
        "BuildTotalsTests.test_a_snapshot_with_the_providers_charge_is_written_and_read_back",
        "BuildTotalsTests.test_the_reserve_counts_the_larger_figure",
    ],
    "KBT-45": [
        "UsageTests.test_requests_that_did_not_report_tokens_are_counted_not_refused",
        "UsageTests.test_a_build_with_an_uncounted_request_is_priced_as_estimated",
        "TimeoutTests.test_a_case_with_an_unmetered_request_is_partly_estimated_not_stopped",
        "TimeoutTests.test_a_case_of_unknown_cost_is_not_priced_by_the_estimate",
        "PassMarkTests.test_a_partly_estimated_case_gives_no_verdict",
    ],
}


def sh(repo, *args, env=None):
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env or GIT_ENV,
        check=True,
    )
    return done.stdout.strip()


def write(repo, path, text):
    target = Path(repo) / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def commit(repo, subject, files, remove=(), author=("T", "t@example.test")):
    """One squash-style commit on main."""
    for path, text in files.items():
        write(repo, path, text)
    for path in remove:
        sh(repo, "rm", "-q", path)
    sh(repo, "add", "-A")
    env = {
        **GIT_ENV,
        "GIT_AUTHOR_NAME": author[0],
        "GIT_AUTHOR_EMAIL": author[1],
    }
    sh(repo, "commit", "-q", "-m", subject, env=env)
    return sh(repo, "rev-parse", "HEAD")


M = "mod/src/main/java/a/"


# DolphinScheduler's pull request template, as the project writes it.
TEMPLATE = """<!--Thanks very much for contributing to Apache DolphinScheduler, we are happy that you want to help us improve DolphinScheduler! -->

<!--Please review https://dolphinscheduler.apache.org/en-us/community/development/pull-request.html before opening a pull request.-->

## Purpose of the pull request

<!--(For example: This pull request adds checkstyle plugin.)-->

## Brief change log

<!--*(for example:)*
  - *Add maven-checkstyle-plugin to root pom.xml*
-->

## Verify this pull request

<!--*(Please pick either of the following options)*-->

This pull request is code cleanup without any test coverage.

*(or)*

This pull request is already covered by existing tests, such as *(please describe tests)*.

(or)

This change added tests and can be verified as follows:

<!--*(example:)*
  - *Added dolphinscheduler-dao tests for end-to-end.*
  - *Added CronUtilsTest to verify the change.*
  - *Manually verified the change by testing locally.* -->

(or)

If your pull request contains incompatible change, you should also add it to `docs/docs/en/guide/upgrade/incompatible.md`
"""

# A filled-in description: the template's headings and options kept, the
# check-list and a screenshot left in, a path in some sentences.
FILLED = """<!--Thanks very much for contributing to Apache DolphinScheduler, we are happy that you want to help us improve DolphinScheduler! -->

<!--Please review https://dolphinscheduler.apache.org/en-us/community/development/pull-request.html before opening a pull request.-->

## Purpose of the pull request

close #12345. The master server picks a worker group by name, so a typo leaves the task waiting for ever.
This change makes `WorkerGroupUtils.checkExists` fail fast instead.

## Brief change log

- Add a check in `WorkerGroupUtils.java` before the task is dispatched.
- Update the error message in dolphinscheduler-api/src/main/resources/messages.properties.
- Return the new `Status.WORKER_GROUP_NOT_EXIST` code to the caller.

## Verify this pull request

This pull request is already covered by existing tests, such as *(please describe tests)*.

This change added tests and can be verified as follows:

  - Added WorkerGroupUtilsTest to verify the change.
  - Manually verified the change by testing locally.

(or)

- [x] Make sure that the commit message is well formed
- [ ] I have updated the documentation

![screenshot](https://user-images.githubusercontent.com/1/2.png)

```
java.lang.NullPointerException at org.apache.Foo
```
"""

# Pull request number -> (title, description), as the API gives them.
PULLS = {
    1: (
        "[Feature-1] Add first thing",
        TEMPLATE + "\nAdd the first thing to the module.\n",
    ),
    3: ("Replace the old module", FILLED),
    6: ("[Fix-6][Core] Handle half a dozen cases", FILLED.replace("12345", "6")),
    7: ("Seventh feature", "## Purpose of the pull request\n\nSeven is added.\n"),
    10: ("See docs/guide/eleven.md", TEMPLATE + "\n- [x] done\n"),
}


def fetched(log=None):
    """A stand-in for the folder of fetched pull requests; ``log`` records numbers."""

    def pulls(number):
        if log is not None:
            log.append(number)
        return PULLS[number]

    return pulls


def make_history(root):
    """main with an initial commit and squash-merged pull requests 1 to 11."""
    repo = Path(root) / "repo"
    repo.mkdir()
    sh(repo, "init", "-q", "-b", "main")
    write(repo, M + "Old.java", "class Old {}\n")
    write(repo, "README.md", "# repo\n")
    write(repo, "docs/knowledge/README.md", "# later knowledge base\n")
    write(repo, ".github/PULL_REQUEST_TEMPLATE.md", TEMPLATE)
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "start")
    commit(repo, "[Feature-1] Add first thing (#1)", {M + "One.java": "1\n"})
    commit(
        repo,
        "Docs only (#2)",
        {
            "docs/x.md": "x\n",
            "mod/src/test/java/a/XTest.java": "x\n",
            "NOTES.md": "n\n",
        },
    )
    commit(
        repo,
        "Replace the old module (#3)",
        {M + "Three.java": "3\n"},
        remove=[M + "Old.java"],
    )
    commit(
        repo,
        "Many files (#4)",
        {f"mod/src/main/java/many/M{i}.java": "m\n" for i in range(13)},
    )
    commit(
        repo,
        "Workflow only (#5)",
        {".github/workflows/w.yml": "w\n", "README.md": "# new\n"},
    )
    commit(
        repo,
        "[Fix-6][Core] Handle half a dozen cases (#6)",
        {
            M + "Six.java": "6\n",
            M + "One.java": "1 changed\n",
            "dolphinscheduler-ui/src/a.xml": "<a/>\n",
        },
    )
    commit(
        repo,
        "Seventh feature (#7)",
        {M + "Seven.java": "7\n", "mod/src/main/resources/application.yaml": "a: 1\n"},
    )
    commit(
        repo,
        "Bump a dependency (#8)",
        {"pom.xml": "<p/>\n"},
        author=("dependabot[bot]", "49699333+dependabot[bot]@users.noreply.github.com"),
    )
    commit(repo, "A direct push without a number", {M + "Nine.java": "9\n"})
    commit(repo, "Name the Eleven class here (#10)", {M + "Eleven.java": "e\n"})
    cutoff = sh(repo, "rev-parse", "HEAD")
    commit(repo, "Later change after the cutoff (#11)", {M + "Late.java": "l\n"})
    return repo, cutoff


def select(repo, cutoff, **kw):
    pulls = kw.pop("pulls", fetched())
    template = kw.pop("template", sel.read_template(repo, cutoff)[1])
    return sel.select_cases(repo, cutoff, pulls, template=template, **kw)


class RuleTests(unittest.TestCase):
    def test_the_scored_files_follow_the_rule(self):
        scored = [
            "a/src/main/java/A.java",
            "a/b.py",
            "x/m.xml",
            "x/a.yaml",
            "x/a.yml",
            "x/a.properties",
            "x/s.sql",
            "Top.java",
        ]
        unscored = [
            "a/src/test/java/ATest.java",  # test folder
            "a/test/A.java",
            "test/A.java",  # a test folder at the root
            "a/tests/b.py",
            "a/ATest.java",
            "a/ATests.java",
            "a/AIT.java",
            "a/test_b.py",
            "docs/A.java",
            ".github/workflows/w.yml",
            "dolphinscheduler-ui/src/a.xml",
            "README.md",
            "a/readme.md",
            "a/data.json",
            "a/Dockerfile",
            "a/app.ts",
        ]
        for path in scored:
            self.assertTrue(kb.is_scored(path), path)
        for path in unscored:
            self.assertFalse(kb.is_scored(path), path)

    def test_a_bot_is_a_name_or_email_with_a_marker(self):
        rule = kb.DOLPHINSCHEDULER
        for name, email in (
            ("dependabot[bot]", "x@y"),
            ("Dependabot", "x@y"),
            ("a", "renovate@x.test"),
            ("Renovate Bot", "x@y"),
            ("a", "1+x[bot]@users.noreply.github.com"),
        ):
            self.assertTrue(rule.is_bot(name, email), (name, email))
        self.assertFalse(rule.is_bot("Ada Lovelace", "ada@example.test"))

    def test_the_rule_round_trips_and_the_prompt_says_what_counts(self):
        rule = kb.Rule.from_dict(kb.DOLPHINSCHEDULER.to_dict())
        self.assertTrue(rule.is_scored("a/B.java"))
        self.assertIn(".java", rule.describe())
        self.assertIn("dolphinscheduler-ui/", rule.describe())
        with self.assertRaises(kb.BacktestError):
            kb.Rule.from_dict({"extensions": []})


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo, self.cutoff = make_history(self.tmp.name)
        self.pulls = Path(self.tmp.name) / "pulls"
        self.pulls.mkdir()
        for number, (title, body) in PULLS.items():
            (self.pulls / f"{number}.json").write_text(
                json.dumps({"title": title, "body": body})
            )

    def test_the_most_recent_qualifying_commits_before_the_cutoff_are_chosen(self):
        cases, base, cutoff, drops = select(self.repo, self.cutoff)
        # 11 is after the cutoff; 10 names its file; 9 has no number; 8 is a bot;
        # 5 and 2 score nothing; 4 has 13 files.
        self.assertEqual([c["pr"] for c in cases], [7, 6, 3, 1])
        self.assertEqual([d["pr"] for d in drops], [10])
        self.assertEqual(cutoff, self.cutoff)
        self.assertEqual(base, sh(self.repo, "rev-parse", cases[-1]["commit"] + "^1"))
        for case in cases:
            self.assertEqual(
                case["parent_commit"], sh(self.repo, "rev-parse", case["commit"] + "^1")
            )

    def test_fewer_cases_than_asked_for_fails_loudly(self):
        saved = Path(self.tmp.name) / "c.md"
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "tests.support.select_backtest_cases",
                "--repo",
                str(self.repo),
                "--cutoff",
                self.cutoff,
                "--pulls",
                str(self.pulls),
                "--cases",
                str(saved),
            ],
            capture_output=True,
            text=True,
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT)},
            check=False,
        )
        self.assertEqual(done.returncode, 2)
        self.assertIn("Only 4 pull requests qualify", done.stderr)
        self.assertFalse(saved.exists())

    def test_the_command_line_writes_the_cases_file(self):
        saved = Path(self.tmp.name) / "backtest/cases.md"
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "tests.support.select_backtest_cases",
                "--repo",
                str(self.repo),
                "--cutoff",
                self.cutoff,
                "--pulls",
                str(self.pulls),
                "--branch",
                "main",
                "--count",
                "4",
                "--cases",
                str(saved),
            ],
            capture_output=True,
            text=True,
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT)},
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Selected 4 cases", done.stdout)
        self.assertEqual(len(kb.read_cases(saved)["cases"]), 4)
        self.assertNotIn("Seven.java", done.stdout)

    def test_only_added_and_modified_scored_files_count(self):
        cases, *_ = select(self.repo, self.cutoff)
        by_pr = {
            c["pr"]: kb.scored_files(self.repo, c["parent_commit"], c["commit"])
            for c in cases
        }
        self.assertEqual(by_pr[3], [M + "Three.java"])  # Old.java was deleted
        self.assertEqual(by_pr[6], [M + "One.java", M + "Six.java"])  # not the UI file
        self.assertEqual(
            by_pr[7], [M + "Seven.java", "mod/src/main/resources/application.yaml"]
        )

    def test_count_limits_the_cases_and_the_base_is_the_earliest_parent(self):
        cases, base, _, _ = select(self.repo, self.cutoff, count=2)
        self.assertEqual([c["pr"] for c in cases], [7, 6])
        self.assertEqual(base, cases[-1]["parent_commit"])

    def test_a_case_left_with_no_text_is_dropped_and_the_next_one_taken(self):
        fetches = []
        cases, _, _, drops = select(self.repo, self.cutoff, pulls=fetched(fetches))
        self.assertNotIn(10, [c["pr"] for c in cases])
        self.assertEqual(drops[0]["reason"], "no text left")
        # Only pull requests that pass the file rule are fetched, newest first.
        self.assertEqual(fetches, [10, 7, 6, 3, 1])
        path = Path(self.tmp.name) / "cases.md"
        sel.write_cases(path, cases, "b" * 40, self.cutoff, drops=drops, branch="main")
        text = path.read_text()
        self.assertIn("Dropped by rule: 1", text)
        self.assertIn("- #10: no text left", text)
        self.assertEqual(kb.read_cases(path)["drops"], drops)
        # A scored file's base name in the text no longer drops a case.
        cases, *_ = select(
            self.repo,
            self.cutoff,
            pulls=lambda n: (
                ("Seven handles the Seven class", "") if n == 7 else PULLS[n]
            ),
        )
        self.assertEqual(cases[0]["requirement"], "Seven handles the Seven class")

    def test_a_fetch_that_has_not_happened_is_asked_for_and_a_bad_one_fails(self):
        with self.assertRaises(sel.NeedPull) as caught:
            sel.read_pull(self.pulls, 99)
        self.assertEqual(caught.exception.number, 99)
        (self.pulls / "98.json").write_text("not json")
        (self.pulls / "97.json").write_text(json.dumps({"title": 5, "body": None}))
        for number in (98, 97):
            with self.assertRaises(kb.BacktestError):
                sel.read_pull(self.pulls, number)
        (self.pulls / "96.json").write_text(json.dumps({"title": "T", "body": None}))
        self.assertEqual(sel.read_pull(self.pulls, 96), ("T", ""))
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "tests.support.select_backtest_cases",
                "--repo",
                str(self.repo),
                "--cutoff",
                self.cutoff,
                "--pulls",
                str(Path(self.tmp.name) / "empty"),
                "--cases",
                str(Path(self.tmp.name) / "c.md"),
            ],
            capture_output=True,
            text=True,
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT)},
            check=False,
        )
        self.assertEqual(done.returncode, sel.NEEDS_EXIT)
        self.assertEqual(done.stderr.strip(), "Needs pull request 10")

    def test_the_fetched_text_is_cut_before_it_is_cleaned_or_stored(self):
        (self.pulls / "95.json").write_text(
            json.dumps({"title": "t" * 400, "body": "b" * 25000})
        )
        title, body = sel.read_pull(self.pulls, 95)
        self.assertEqual((len(title), len(body)), (300, 20000))

    def test_a_number_that_is_not_a_pull_request_is_dropped_and_the_next_taken(self):
        def pulls(number):
            if number == 7:
                raise sel.NotAPull(number)
            return PULLS[number]

        cases, _, _, drops = select(self.repo, self.cutoff, pulls=pulls)
        self.assertNotIn(7, [c["pr"] for c in cases])
        self.assertIn(
            {"pr": 7, "reason": "not a pull request"},
            [{"pr": d["pr"], "reason": d["reason"]} for d in drops],
        )
        (self.pulls / "94.json").write_text('{"not_a_pull_request": true}')
        with self.assertRaises(sel.NotAPull):
            sel.read_pull(self.pulls, 94)

    def test_the_template_is_read_from_the_repo_at_the_cutoff(self):
        path, lines = sel.read_template(self.repo, self.cutoff)
        self.assertEqual(path, ".github/PULL_REQUEST_TEMPLATE.md")
        self.assertIn(
            "this pull request is code cleanup without any test coverage.", lines
        )
        self.assertIn("(or)", lines)
        self.assertNotIn("purpose of the pull request", " ".join(lines))  # headings
        bare = Path(self.tmp.name) / "bare"
        bare.mkdir()
        sh(bare, "init", "-q", "-b", "main")
        write(bare, "a.txt", "a\n")
        sh(bare, "add", "-A")
        sh(bare, "commit", "-q", "-m", "a")
        self.assertEqual(sel.read_template(bare, "HEAD"), (None, []))

    def test_the_cases_file_holds_no_answers_and_round_trips(self):
        cases, base, cutoff, drops = select(self.repo, self.cutoff)
        path = Path(self.tmp.name) / "backtest/cases.md"
        sel.write_cases(
            path,
            cases,
            base,
            cutoff,
            drops=drops,
            branch="main",
            template=sel.read_template(self.repo, cutoff),
        )
        text = path.read_text()
        self.assertIn("| PR | Commit | Parent commit | Requirement |", text)
        self.assertNotIn("scored_files", text)
        self.assertNotIn("Seven.java", text)
        document = kb.read_cases(path)
        # The title and description as fetched are stored, so the hash covers them.
        self.assertEqual(document["cases"], cases)
        self.assertEqual(document["cases"][1]["title"], PULLS[6][0])
        self.assertEqual(document["cases"][1]["body"], PULLS[6][1])
        self.assertEqual(
            document["template"]["path"], ".github/PULL_REQUEST_TEMPLATE.md"
        )
        self.assertTrue(document["template"]["lines"])
        self.assertEqual(document["base_commit"], base)
        self.assertEqual(
            kb.Rule.from_dict(document["rule"]).to_dict(), kb.DOLPHINSCHEDULER.to_dict()
        )

    def test_no_qualifying_commit_is_an_error(self):
        with self.assertRaises(kb.BacktestError):
            select(
                self.repo,
                self.cutoff,
                count=1,
                rule=kb.Rule((".nothing",), (), (), (), ()),
            )

    def test_a_cases_file_without_a_json_block_is_refused(self):
        path = Path(self.tmp.name) / "c.md"
        path.write_text("# nothing\n")
        with self.assertRaises(kb.BacktestError):
            kb.read_cases(path)

    def test_the_selection_reads_git_only(self):
        text = (ROOT / "tests/support/select_backtest_cases.py").read_text()
        self.assertNotIn("urllib", text)
        self.assertNotIn("socket", text)
        self.assertNotIn("api.github.com", text)


class RequirementTests(unittest.TestCase):
    template = kb.template_lines(TEMPLATE)

    def clean(self, title, body, **kw):
        return kb.clean_requirement(title, body, self.template, **kw)

    def test_a_realistic_description_keeps_the_prose_and_loses_the_rest(self):
        text = self.clean("[Fix-6][Core] Handle half a dozen cases", FILLED)
        self.assertEqual(
            text,
            "Handle half a dozen cases close #12345. The master server "
            "picks a worker group by name, so a typo leaves the task waiting for ever. "
            "This change makes `WorkerGroupUtils.checkExists` fail fast instead. "
            "Return the new `Status.WORKER_GROUP_NOT_EXIST` code to the caller. "
            "Added WorkerGroupUtilsTest to verify the change.",
        )
        # Class and method names stay; comments, headings, template lines,
        # check-lists, images, fenced code and sentences with a path do not.
        for gone in (
            "Thanks very much",
            "Purpose of the pull request",
            "Brief change log",
            "code cleanup",
            "already covered by existing tests",
            "Make sure that the commit message",
            "screenshot",
            "NullPointerException",
            "WorkerGroupUtils.java",
            "messages.properties",
            "Manually verified",
        ):
            self.assertNotIn(gone, text)

    def test_an_untouched_template_leaves_nothing(self):
        self.assertEqual(self.clean("", TEMPLATE), "")
        self.assertEqual(self.clean("", TEMPLATE + "\n- [x] Done\n"), "")

    def test_comments_code_images_headings_and_check_lists_go_even_when_unclosed(self):
        body = (
            "Kept one.\r\n<!-- gone\r\nstill gone -->\r\n# Heading\r\n"
            "- [ ] unchecked\r\n* [X] checked\r\n1. [x] numbered\r\n"
            "![alt](https://x.test/i.png) ![ref][img] <img src=a.png>\r\n"
            "```java\r\nclass Gone {}\r\n```\r\n~~~\r\nalso gone\r\n~~~\r\n"
            "Kept two.\r\n<!-- unclosed comment to the end\r\nGone three."
        )
        self.assertEqual(self.clean("", body), "Kept one. Kept two.")
        self.assertEqual(self.clean("", "Kept.\n```\nnever closed\nGone."), "Kept.")
        self.assertEqual(self.clean("Title.", None), "Title.")
        self.assertEqual(self.clean(None, "Body."), "Body.")

    def test_link_text_stays_unless_it_is_a_path_and_targets_never_do(self):
        body = (
            "See [the guide](https://x.test/a/b) and [docs/a.md](https://x.test/b) "
            "and [ref text][1] and [other][2]. Visit https://example.test/some/page now.\n"
            "\n[1]: https://x.test/ref\n"
        )
        # `[other][2]` has no definition, so it is not a link.
        self.assertEqual(
            self.clean("", body),
            "See the guide and and ref text and [other][2]. Visit now.",
        )
        self.assertNotIn("x.test", self.clean("", body))

    def test_a_sentence_with_a_file_path_is_dropped_whole_but_names_stay(self):
        body = (
            "Fix Foo.getBar() for version 3.2.1, e.g. when a task is empty. "
            "Change src/main/Foo.java first. Then edit application.YAML. "
            "Update docs/guide.md. Edit pom.xml. Use node.js for a.sh. "
            "The org.apache.dolphinscheduler.api.Foo class stays. And/or this."
        )
        self.assertEqual(
            self.clean("", body),
            "Fix Foo.getBar() for version 3.2.1, e.g. when a task is empty. "
            "The org.apache.dolphinscheduler.api.Foo class stays.",
        )
        for word in (
            "a/b",
            "src/main/Foo.java",
            "x.yml",
            "A.kts",
            "b.gradle",
            "c.tsx",
            "d.txt",
        ):
            self.assertTrue(kb.is_path_word(word), word)
        for word in ("Foo.getBar()", "e.g.", "3.2.1", "Status.OK", "plain", "(see)"):
            self.assertFalse(kb.is_path_word(word), word)

    def test_every_way_a_file_path_can_appear_drops_its_sentence(self):
        sentences = [
            "See dolphinscheduler-api/src/main/java/Foo.java:120 for the bug.",
            "Fix the leak (see WorkflowServiceImpl.java).",
            'Edit "application.yaml".',
            "Edit **Foo.java**.",
            "Open the file `Foo.java`.",
            "Change in api/src/Foo.java#L10 today.",
            "Touch a/b/C.java,d/e/F.java now.",
            "Set config=conf/application.yaml please.",
            "Foo.java's parser is wrong.",
            "Look in ~/conf/common.properties now.",
        ]
        for sentence in sentences:
            self.assertEqual(self.clean("", sentence + " Kept here."), "Kept here.")
            self.assertEqual(self.clean("", sentence), "", sentence)

    def test_ordinary_words_and_version_numbers_are_not_paths(self):
        for word in ("e.g.", "i.e.", "3.2.1", "v1.2", "etc.", "Foo.getBar()", "node"):
            self.assertFalse(kb.is_path_word(word), word)
        # "and/or" holds a slash between name characters, which counts.
        self.assertTrue(kb.is_path_word("and/or"))
        self.assertEqual(
            self.clean("", "Use 3.2.1, i.e. the new one, e.g. today."),
            "Use 3.2.1, i.e. the new one, e.g. today.",
        )

    def test_indented_fences_and_setext_headings_go(self):
        body = (
            "Kept one.\n\n- an item\n\n    ```\n    code with words\n    ```\n\n"
            "Heading text\n============\n\nKept two.\n\nOther heading\n---\n\n"
            "Kept three."
        )
        self.assertEqual(
            self.clean("", body), "Kept one. an item Kept two. Kept three."
        )

    def test_the_title_loses_its_pull_request_number_and_leading_tags(self):
        self.assertEqual(
            self.clean("[Fix-6][Core] Handle the cases (#6)", ""), "Handle the cases"
        )
        self.assertEqual(
            self.clean("Keep [this] tag (#6) here", ""), "Keep [this] tag (#6) here"
        )

    def test_a_text_of_nothing_but_openers_is_cleaned_in_linear_time(self):
        for opener in (
            "[",
            "![",
            "(",
            "*",
            "[a](",
            "![a](",
            "[a][",
            "<a:",
            "<img ",
            "a",
        ):
            body = (opener * 20000)[:20000]
            started = time.monotonic()
            self.clean("", body)
            self.clean(body, "")
            self.assertLess(time.monotonic() - started, 1.0, opener)

    def test_the_extensions_are_the_scored_ones_and_the_fixed_extra_ones(self):
        scored = {e.lstrip(".") for e in kb.DOLPHINSCHEDULER.extensions}
        extra = {"md", "json", "ts", "tsx", "js", "sh", "txt", "gradle", "kts"}
        self.assertEqual(set(kb.PATH_EXTENSIONS), scored | extra)

    def test_a_list_keeps_the_items_without_a_path_and_wrapped_lines_stay_whole(self):
        body = (
            "- Item one names Foo.java here.\n- Item two is fine.\n"
            "- Item three wraps over\n  two lines and stays.\n\n"
            "A paragraph that wraps\nover two lines. Its second sentence names a/b."
        )
        self.assertEqual(
            self.clean("A title", body),
            "A title Item two is fine. Item three wraps over two lines and stays. "
            "A paragraph that wraps over two lines.",
        )

    def test_a_title_that_loses_every_sentence_leaves_the_description(self):
        self.assertEqual(
            self.clean("Fix docs/guide/a.md", "The body stays."), "The body stays."
        )
        self.assertEqual(self.clean("Fix docs/guide/a.md", "Also b.sh."), "")

    def test_the_runtime_expansion_sequences_are_neutralised(self):
        text = self.clean(
            "Use {env:HOME} now.", "And {FILE:x} and {{file:y}} too. {Env:Z}"
        )
        self.assertNotIn("{env:", text.lower())
        self.assertNotIn("{file:", text.lower())
        self.assertFalse(kb.substitution.contains(text))
        self.assertIn("{ env:HOME}", text)

    def test_the_text_is_cut_at_a_sentence_end_at_2000_characters(self):
        body = " ".join(f"Sentence number {i} is here." for i in range(300))
        text = self.clean("Title.", body)
        self.assertLessEqual(len(text), 2000)
        self.assertTrue(text.endswith("is here."))
        self.assertGreater(len(text), 1950)
        self.assertEqual(kb.REQUIREMENT_LIMIT, 2000)
        self.assertEqual(
            self.clean("Title.", body, limit=60),
            "Title. Sentence number 0 is here. Sentence number 1 is here.",
        )
        one = "x" * 2500 + "."
        self.assertEqual(self.clean("", one), "")  # no whole sentence fits

    def test_control_characters_go_and_the_prompt_neutralises_again(self):
        self.assertEqual(self.clean("A\x00B\x1b.", "C\x7fD."), "A B . C D.")
        prompt = kb.prompt_for("see {env:HOME}")
        self.assertNotIn("{env:", prompt)

    def test_a_body_with_a_json_fence_and_bars_round_trips_through_the_cases_file(self):
        body = 'Text | with bars.\n```json\n{"a": 1}\n```\nAfter.\n'
        with TemporaryDirectory() as tmp:
            case = {
                "pr": 5,
                "commit": "c" * 40,
                "parent_commit": "p" * 40,
                "title": "T | U",
                "body": body,
                "requirement": self.clean("T | U", body),
            }
            path = Path(tmp) / "cases.md"
            sel.write_cases(path, [case], "p" * 40, "c" * 40)
            document = kb.read_cases(path)
            self.assertEqual(document["cases"], [case])
            self.assertEqual(case["requirement"], "T | U Text | with bars. After.")


class ScoreTests(unittest.TestCase):
    def test_f1_recall_and_precision(self):
        f1, recall, precision = kb.score(["a", "b", "c", "d"], ["a", "b"])
        self.assertAlmostEqual(recall, 1.0)
        self.assertAlmostEqual(precision, 0.5)
        self.assertAlmostEqual(f1, 2 * 0.5 * 1.0 / 1.5)
        self.assertEqual(kb.score(["x"], ["a"]), (0.0, 0.0, 0.0))
        self.assertEqual(kb.score([], ["a"]), (0.0, 0.0, 0.0))
        self.assertEqual(kb.score(["a", "b"], ["b", "a"]), (1.0, 1.0, 1.0))

    def test_the_last_json_block_is_the_answer(self):
        text = 'first {"files": ["x.py"]}\nthen\n{"files": ["./a.py", "b.py", "a.py"]}'
        self.assertEqual(kb.parse_answer(text), (["a.py", "b.py"], True))

    def test_the_answer_is_found_inside_runtime_json_events(self):
        event = {"type": "text", "part": {"text": 'ok {"files": ["a/b.py"]}'}}
        self.assertEqual(kb.parse_answer(json.dumps(event)), (["a/b.py"], True))

    def test_more_than_15_paths_or_none_is_not_a_valid_answer(self):
        files = [f"f{i}.py" for i in range(16)]
        self.assertEqual(kb.parse_answer(json.dumps({"files": files})), ([], False))
        self.assertEqual(kb.parse_answer('{"files": []}'), ([], False))
        ok = [f"f{i}.py" for i in range(15)]
        self.assertEqual(kb.parse_answer(json.dumps({"files": ok})), (ok, True))
        self.assertEqual(kb.parse_answer("I could not decide."), ([], False))
        self.assertEqual(kb.parse_answer('{"files": "a.py"}'), ([], False))


def run_record(pr, condition, f1, tokens=1000, exit_status=0, **extra):
    """A finished run. ``tokens`` is all new input; it costs $1 per 1,000."""
    known = tokens is not None
    cost = Decimal(tokens or 0) / 1000
    return {
        "pr": pr,
        "condition": condition,
        "files": ["a"],
        "parsed": True,
        "f1": f1,
        "recall": f1,
        "precision": f1,
        "input_tokens": tokens,
        "new_tokens": tokens,
        "cache_write_tokens": 0 if known else None,
        "cache_read_tokens": 0 if known else None,
        "output_tokens": 10,
        "cost_usd": str(cost) if known else None,
        "cost_parts": {
            "new": str(cost),
            "write": "0",
            "read": "0",
            "output": "0",
        }
        if known
        else None,
        "cost_note": None,
        "seconds": 1.0,
        "exit_status": exit_status,
        "models": ["m"],
        **extra,
    }


def cohort(condition, f1s, tokens=1000, **extra):
    return [run_record(i, condition, f, tokens, **extra) for i, f in enumerate(f1s)]


def usage_answer(rows, kinds_reported=True):
    """A `keeplane usage --json` answer; each row is ``(model, this-month fields)``."""
    return json.dumps(
        {
            "time_zone": "UTC",
            "today": "2026-12-10",
            "month": "2026-12",
            "kinds_reported": kinds_reported,
            "price_list": None,
            "models": [
                {
                    "model": name,
                    "cost_status": "local",
                    "today": period,
                    "this_month": period,
                }
                for name, period in rows
            ],
        }
    )


def month(tokens_in, tokens_out, write=0, read=0, missing=0, **extra):
    return {
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "cache_write_tokens": write,
        "cache_read_tokens": read,
        "requests": 1,
        "requests_without_usage": 0,
        "requests_without_kinds": missing,
        **extra,
    }


class UsageTests(unittest.TestCase):
    def test_the_usage_answer_gives_the_three_kinds_of_input(self):
        text = usage_answer([("m", month(1000, 50, write=200, read=400))])
        self.assertEqual(
            kb.parse_usage(text), {"m": kb.Usage(1000, 50, 400, 200, 400, 0, 0, 1)}
        )
        self.assertEqual(kb.parse_usage(usage_answer([])), {})

    def test_the_usage_of_a_timed_out_turn_counts_towards_the_limit(self):
        # Task 013-22: the answer now holds the turn's tokens and its mark; the
        # reading before and after the case includes them in the case's cost.
        before = kb.parse_usage(usage_answer([("m", month(1000, 50))]))
        after = kb.parse_usage(
            usage_answer([("m", month(3000, 150, timed_out_turns=1))])
        )
        delta = kb.usage_delta(before, after)
        self.assertEqual((delta["m"].input, delta["m"].output), (2000, 100))

    def test_an_older_cli_has_no_kinds_and_a_wrong_sum_has_none_either(self):
        old = month(1000, 50)
        for name in (
            "cache_write_tokens",
            "cache_read_tokens",
            "requests_without_kinds",
        ):
            del old[name]
        parsed = kb.parse_usage(usage_answer([("m", old)]))
        self.assertEqual(parsed, {"m": kb.Usage(1000, 50, None, None, None, None, 0, 1)})
        parsed = kb.parse_usage(usage_answer([("m", month(100, 5, write=80, read=80))]))
        self.assertIsNone(parsed["m"].new)
        # An older server says so: the zeros it sends are not kinds.
        parsed = kb.parse_usage(
            usage_answer([("m", month(1000, 50))], kinds_reported=False)
        )
        self.assertEqual(parsed, {"m": kb.Usage(1000, 50, None, None, None, None, 0, 1)})

    def test_requests_that_did_not_report_tokens_are_counted_not_refused(self):
        # KBT-45: the count is kept, and the case is priced as partly estimated.
        parsed = kb.parse_usage(
            usage_answer([("m", month(10, 1, requests_without_usage=2))])
        )
        self.assertEqual(parsed["m"].unmetered, 2)
        before = kb.parse_usage(usage_answer([("m", month(10, 1))]))
        delta = kb.usage_delta(before, parsed)
        self.assertEqual(delta["m"].unmetered, 2)
        # A count that went down (a new month) is no reading.
        self.assertIsNone(kb.usage_delta(parsed, before))
    def test_a_build_with_an_uncounted_request_is_priced_as_estimated(self):
        # ADR 035 section 9: the missing request costs the dearest per-request
        # figure; with no figure at all the build's cost stays unknown.
        with TemporaryDirectory() as folder:
            prices = Path(folder) / "prices.json"
            prices.write_text(
                json.dumps(
                    {
                        "date": "2026-11-09",
                        "prices": [
                            {
                                "provider": "anthropic",
                                "model": "m",
                                "input_per_million": "1000000",
                                "output_per_million": "1000000",
                                "cache_read_per_million": "100000",
                                "cache_write_per_million": "1250000",
                            }
                        ],
                    }
                )
            )
            priced = kb.Prices(prices)
            before = {"m": kb.Usage(0, 0, 0, 0, 0, 0, 0, 0)}
            # Two requests: one counted (100 in, 20 out = $120), one without tokens.
            after = {"m": kb.Usage(100, 20, 100, 0, 0, 0, 1, 2)}
            result = self.build_cost(before, after, priced)
            self.assertEqual(Decimal(result["cost_usd"]), Decimal(240))
            self.assertEqual(result["estimated_requests"], 1)
            # Nothing counted anywhere: no estimate exists, the cost is unknown.
            after = {"m": kb.Usage(0, 0, 0, 0, 0, 0, 1, 1)}
            self.assertIsNone(self.build_cost(before, after, priced)["cost_usd"])

    def build_cost(self, before, after, prices=None):
        with TemporaryDirectory() as folder:
            for name, totals in (("b.json", before), ("a.json", after)):
                (Path(folder) / name).write_text(
                    json.dumps({m: list(v) for m, v in totals.items()})
                )
            # With a request that had no tokens the prices are never reached.
            return kb.build_usage(
                Path(folder) / "b.json", Path(folder) / "a.json", prices
            )

        for bad in (
            "",
            "not json",
            "[]",
            '{"models": 3}',
            '{"models": [{"model": "m"}]}',
        ):
            with self.assertRaises(kb.UsageUnavailable, msg=bad):
                kb.parse_usage(bad)
        with self.assertRaises(kb.UsageUnavailable):
            kb.parse_usage(
                usage_answer([("m", {"input_tokens": True, "output_tokens": 1})])
            )

    def test_a_case_is_the_change_between_two_readings_by_kind(self):
        before = kb.parse_usage(usage_answer([("m", month(1000, 50, 200, 100))]))
        after = kb.parse_usage(usage_answer([("m", month(3000, 90, 700, 600))]))
        self.assertEqual(
            kb.usage_delta(before, after), {"m": kb.Usage(2000, 40, 1000, 500, 500, 0)}
        )
        self.assertEqual(
            kb.sum_kinds(kb.usage_delta(before, after)), (2000, 40, 1000, 500, 500)
        )
        # A model first seen in the second reading starts from zero.
        self.assertEqual(
            kb.usage_delta({}, after), {"m": kb.Usage(3000, 90, 1700, 700, 600, 0, 0, 1)}
        )
        self.assertIsNone(kb.usage_delta(None, after))
        self.assertIsNone(kb.usage_delta(after, before))  # the month rolled over

    def test_steps_without_kinds_leave_the_case_without_kinds(self):
        before = kb.parse_usage(usage_answer([("m", month(1000, 50))]))
        lacking = kb.parse_usage(usage_answer([("m", month(2000, 60, missing=1))]))
        delta = kb.usage_delta(before, lacking)
        self.assertEqual(delta, {"m": kb.Usage(1000, 10, None, None, None, 1)})
        self.assertEqual(kb.sum_kinds(delta), (1000, 10, None, None, None))
        old = {"m": kb.Usage(1000, 50, None, None, None, None)}  # an older CLI
        delta = kb.usage_delta(old, lacking)
        self.assertIsNone(delta["m"].new)

    def test_each_kind_is_priced_at_its_own_rate_from_the_models_row(self):
        with TemporaryDirectory() as tmp:
            prices = BudgetTests().prices(
                tmp, "1000000", "2000000", "1250000", "100000"
            )
            # 400 new at 1, 200 written at 1.25, 400 read at 0.1, 10 out at 2 (US$ per token).
            usage = kb.Usage(1000, 10, 400, 200, 400, 0)
            self.assertEqual(
                prices.cost_parts("claude-test", usage),
                {
                    "new": Decimal(400),
                    "write": Decimal(250),
                    "read": Decimal(40),
                    "output": Decimal(20),
                },
            )
            self.assertEqual(prices.cost("claude-test", usage), Decimal(710))
            self.assertEqual(
                prices.rates("claude-test"),
                {
                    "new": "1000000",
                    "write": "1250000",
                    "read": "100000",
                    "output": "2000000",
                },
            )
            # Never list price when the kinds are missing, or the model is unknown.
            self.assertIsNone(
                prices.cost("claude-test", kb.Usage(1000, 10, None, None, None, None))
            )
            self.assertIsNone(prices.cost("claude-other", usage))

    def test_the_rates_in_the_shipped_price_list_are_read_when_it_has_them(self):
        prices = kb.Prices()
        row = prices.rows["claude-haiku-4-5"]
        self.assertEqual(row["new"], Decimal(1))
        self.assertEqual(row["output"], Decimal(5))
        for rate in ("write", "read"):
            self.assertTrue(row[rate] is None or row[rate] > 0)


class PassMarkTests(unittest.TestCase):
    def test_lower_real_cost_at_a_score_that_is_no_worse_passes(self):
        passed, text = kb.pass_mark(
            cohort("with", [0.5, 0.5], 750), cohort("without", [0.4, 0.4], 1000), 2
        )
        self.assertIs(passed, True)
        self.assertEqual(
            text,
            "Pass: the knowledge base cost 25.0% less (estimate $1.5000 with, "
            "$2.0000 without) at a score that is no worse (mean F1 0.500 with, "
            "0.400 without). "
            "A difference this small over 2 cases from one run is not proof.",
        )

    def test_a_partly_estimated_case_gives_no_verdict(self):
        with_runs = cohort("with", [0.5, 0.5], 750)
        with_runs[0]["priced_as"] = kb.PRICED_PARTLY
        passed, text = kb.pass_mark(
            with_runs, cohort("without", [0.4, 0.4], 1000), 2
        )
        self.assertIsNone(passed)
        self.assertIn("partly estimated", text)

    def test_a_tie_on_the_score_still_passes(self):
        passed, text = kb.pass_mark(
            cohort("with", [0.3, 0.3], 900), cohort("without", [0.3, 0.3], 1000), 2
        )
        self.assertIs(passed, True)
        self.assertIn("mean F1 0.300 with, 0.300 without", text)

    def test_a_higher_real_cost_fails_naming_the_cost(self):
        passed, text = kb.pass_mark(
            cohort("with", [0.5, 0.5], 1500), cohort("without", [0.4, 0.4], 1000), 2
        )
        self.assertIs(passed, False)
        self.assertTrue(text.startswith("Fail: it cost 50.0% more"))
        self.assertIn("the score was no worse", text)
        passed, text = kb.pass_mark(
            cohort("with", [0.5, 0.5], 1000), cohort("without", [0.4, 0.4], 1000), 2
        )
        self.assertIs(passed, False)
        self.assertIn("did not cost less (the same estimate", text)

    def test_a_worse_score_fails_naming_the_score(self):
        passed, text = kb.pass_mark(
            cohort("with", [0.2, 0.2], 500), cohort("without", [0.4, 0.4], 1000), 2
        )
        self.assertIs(passed, False)
        self.assertEqual(
            text,
            "Fail: the score was worse (mean F1 0.200 with, 0.400 without), "
            "although it cost 50.0% less (estimate $1.0000 with, $2.0000 without). "
            "A difference this small over 2 cases from one run is not proof.",
        )

    def test_both_parts_failing_says_both(self):
        passed, text = kb.pass_mark(
            cohort("with", [0.2, 0.2], 1500), cohort("without", [0.4, 0.4], 1000), 2
        )
        self.assertIs(passed, False)
        self.assertIn("cost 50.0% more", text)
        self.assertIn("and the score was worse", text)
        self.assertTrue(text.endswith("is not proof."))

    def test_the_scores_are_compared_to_three_decimals(self):
        # 0.4996 and 0.5003 round to 0.500 on both sides: a tie, so it passes.
        passed, _ = kb.pass_mark(
            cohort("with", [0.4996], 10), cohort("without", [0.5003], 20), 1
        )
        self.assertIs(passed, True)
        passed, _ = kb.pass_mark(
            cohort("with", [0.4994], 10), cohort("without", [0.5003], 20), 1
        )
        self.assertIs(passed, False)

    def test_no_verdict_cases(self):
        good_with, good_without = (
            cohort("with", [0.5, 0.5]),
            cohort("without", [0.4, 0.4]),
        )
        for with_, without, count, words in (
            (
                cohort("with", [0.5, 0.5], exit_status=1),
                good_without,
                2,
                "1 run failed or timed out" if False else "2 runs failed",
            ),
            (
                good_with,
                cohort("without", [0.4, 0.4], exit_status="timeout"),
                2,
                "2 runs failed",
            ),
            (
                cohort("with", [0.5, 0.5], tokens=None),
                good_without,
                2,
                "no token count",
            ),
            (
                cohort("with", [0.5, 0.5], new_tokens=None),
                good_without,
                2,
                "no token kinds",
            ),
            (
                cohort("with", [0.5, 0.5], cost_usd=None),
                good_without,
                2,
                "no token kinds",
            ),
            (good_with, good_without[:1], 2, "Only 1 of 2 cases"),
            (
                cohort("with", [0.09, 0.0]),
                cohort("without", [0.05, 0.0]),
                2,
                "below 0.10",
            ),
        ):
            passed, text = kb.pass_mark(with_, without, count)
            self.assertIsNone(passed, text)
            self.assertIn(words, text)
            self.assertNotIn("Pass:", text)
            self.assertNotIn("Fail:", text)
        # One of two below 0.10 is still a verdict.
        passed, _ = kb.pass_mark(
            cohort("with", [0.2, 0.2], 500), cohort("without", [0.05, 0.05], 1000), 2
        )
        self.assertIs(passed, True)
        # Exactly 0.10 is not below 0.10.
        passed, _ = kb.pass_mark(
            cohort("with", [0.1]), cohort("without", [0.05], 2000), 1
        )
        self.assertIs(passed, True)


class CaseFolderTests(unittest.TestCase):
    def test_the_folder_holds_the_parent_files_and_no_history(self):
        with TemporaryDirectory() as tmp:
            repo, cutoff = make_history(tmp)
            cases, *_ = select(repo, cutoff)
            case = next(c for c in cases if c["pr"] == 3)
            folder = Path(tmp) / "case"
            kb.make_case_folder(repo, case["parent_commit"], folder)
            self.assertEqual(sh(folder, "rev-list", "--count", "--all"), "1")
            self.assertEqual(sh(folder, "log", "--format=%s"), "Starting point")
            self.assertTrue((folder / (M + "Old.java")).is_file())
            self.assertFalse((folder / (M + "Three.java")).exists())  # the change
            self.assertFalse((folder / (M + "Late.java")).exists())  # later history
            self.assertFalse((folder / "docs/knowledge").exists())
            self.assertEqual(sh(folder, "status", "--porcelain"), "")

    def test_the_staged_knowledge_base_has_no_backtest_folder_or_links(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "kb"
            write(source, "README.md", "# kb\n")
            write(source, "components.md", "a\n")
            write(source, "backtest/cases.md", "mod/Secret.java\n")
            (source / "link").symlink_to("backtest/cases.md")
            staged = kb.stage_knowledge(source, Path(tmp) / "staged")
            names = sorted(
                str(p.relative_to(staged)) for p in staged.rglob("*") if p.is_file()
            )
            self.assertEqual(names, ["README.md", "components.md"])
            self.assertFalse((staged / "backtest").exists())

    def test_the_staged_index_has_regular_files_only(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "ix"
            write(source, "manifest.json", "{}")
            write(source, "uses.jsonl", "x\n")
            (source / "link").symlink_to("uses.jsonl")
            staged = kb.stage_index(source, Path(tmp) / "staged")
            names = sorted(p.name for p in staged.rglob("*") if p.is_file())
            self.assertEqual(names, ["manifest.json", "uses.jsonl"])

    def test_a_folder_that_is_not_a_knowledge_base_or_index_is_refused(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaises(kb.BacktestError):
                kb.stage_knowledge(tmp, Path(tmp) / "out")
            with self.assertRaises(kb.BacktestError):
                kb.stage_index(tmp, Path(tmp) / "out")

    def test_the_prompt_asks_for_no_changes_and_a_json_answer(self):
        prompt = kb.prompt_for("do the thing")
        self.assertIn("without changing it", prompt)
        self.assertIn('{"files": [', prompt)
        self.assertIn("at most 15", prompt)
        self.assertIn(".java", prompt)
        self.assertIn("dolphinscheduler-ui/", prompt)
        self.assertTrue(prompt.endswith("Requirement: do the thing"))


class Rehearsal:
    """A backtest run with the stand-in command on the synthetic repo."""

    def __init__(
        self,
        test,
        answers,
        tokens="1000,200",
        price=("1", "1", "1.25", "0.1"),
        pulls=None,
        **options,
    ):
        self.test = test
        tmp = TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo, self.cutoff = make_history(self.root)
        cases, base, cutoff, drops = select(
            self.repo, self.cutoff, count=3, pulls=pulls or fetched()
        )
        self.cases = cases
        self.base = base
        self.cases_file = self.root / "inputs/cases.md"
        sel.write_cases(self.cases_file, cases, base, cutoff, drops=drops)
        self.knowledge = self.root / "knowledge"
        write(self.knowledge, "README.md", "# overview\n")
        write(self.knowledge, "components.md", "src\n")
        write(self.knowledge, "backtest/cases.md", self.cases_file.read_text())
        self.index = self.root / "index"
        write(self.index, "manifest.json", json.dumps({"commit": base}))
        write(self.index, "uses.jsonl", "{}\n")
        self.prices = self.root / "prices.json"
        self.prices.write_text(
            json.dumps(
                {
                    "date": "2026-11-09",
                    "prices": [
                        {
                            "provider": "anthropic",
                            "model": "claude-test",
                            "input_per_million": price[0],
                            "output_per_million": price[1],
                            "cache_write_per_million": price[2],
                            "cache_read_per_million": price[3],
                        }
                    ],
                }
            )
        )
        self.log = self.root / "fake.log"
        self.out = self.root / "out"
        self.env = {
            "FAKE_STATE": str(self.root / "state.json"),
            "FAKE_LOG": str(self.log),
            "FAKE_COUNTS": tokens,
            "FAKE_ANSWERS": json.dumps(answers),
            "LIVE_ANTHROPIC_API_KEY": "sk-should-never-reach-the-cli",
        }
        arguments = {
            "max-cost": "15",
            **{k.replace("_", "-"): v for k, v in options.items()},
        }
        self.options = kb.add_arguments(argparse.ArgumentParser()).parse_args(
            [
                "--cases",
                str(self.cases_file),
                "--model",
                "claude-test",
                "--out",
                str(self.out),
                "--knowledge",
                str(self.knowledge),
                "--index",
                str(self.index),
                "--repo",
                str(self.repo),
                "--price-list",
                str(self.prices),
                "--keeplane",
                f"{sys.executable} {FAKE}",
                "--keep-privileges",
                *[
                    str(x)
                    for key, value in arguments.items()
                    for x in ("--" + key, value)
                ],
            ]
        )

    def run(self):
        old = dict(os.environ)
        os.environ.update(self.env)
        try:
            return kb.run_backtest(self.options)
        finally:
            os.environ.clear()
            os.environ.update(old)

    @property
    def results(self):
        return json.loads((self.out / "results.json").read_text())

    @property
    def seen(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]


class RunTests(unittest.TestCase):
    def rehearse(self, **kw):
        return Rehearsal(self, {"with": [], "without": []}, **kw)

    def test_both_conditions_are_run_and_scored_for_every_case(self):
        r = self.rehearse()
        r.env["FAKE_ANSWERS"] = json.dumps(
            {"with": [M + "Seven.java"], "without": [M + "Seven.java", "x.py", "y.py"]}
        )
        self.assertIsInstance(r.run(), str)
        runs = r.results["runs"]
        self.assertEqual(len(runs), 6)
        seven = {x["condition"]: x for x in runs if x["pr"] == 7}
        # PR 7 scored two files (Seven.java and application.yaml).
        self.assertAlmostEqual(seven["with"]["f1"], 2 / 3)
        self.assertEqual(seven["with"]["input_tokens"], 1000)
        self.assertEqual(seven["with"]["output_tokens"], 200)
        self.assertEqual(seven["with"]["models"], ["claude-test"])
        self.assertEqual(Decimal(seven["with"]["cost_usd"]), Decimal("0.0012"))
        self.assertEqual(seven["with"]["new_tokens"], 1000)
        self.assertEqual(
            (seven["with"]["cache_write_tokens"], seven["with"]["cache_read_tokens"]),
            (0, 0),
        )
        self.assertIn("n = 3, single run", (r.out / "report.md").read_text())

    def test_each_kind_of_input_is_kept_and_priced_at_its_own_rate(self):
        # 1,000 input in all: 300 new, 300 written for reuse, 400 read again.
        r = self.rehearse(tokens="1000,200,300,400")
        r.options.condition = "with"
        r.run()
        run = r.results["runs"][0]
        self.assertEqual(
            (
                run["input_tokens"],
                run["new_tokens"],
                run["cache_write_tokens"],
                run["cache_read_tokens"],
                run["output_tokens"],
            ),
            (1000, 300, 300, 400, 200),
        )
        # $1 / $1.25 / $0.10 / $1 per million for new, write, read and output.
        self.assertEqual(
            {k: Decimal(v) for k, v in run["cost_parts"].items()},
            {
                "new": Decimal("0.0003"),
                "write": Decimal("0.000375"),
                "read": Decimal("0.00004"),
                "output": Decimal("0.0002"),
            },
        )
        self.assertEqual(Decimal(run["cost_usd"]), Decimal("0.000915"))
        self.assertEqual(
            r.results["rates"],
            {"new": "1", "write": "1.25", "read": "0.1", "output": "1"},
        )

    def test_usage_without_the_kinds_has_no_cost_and_no_verdict(self):
        for variable, value in (("FAKE_NO_KINDS", "1"), ("FAKE_MISSING_KINDS", "1")):
            r = self.rehearse()
            r.env[variable] = value
            r.run()
            self.assertEqual(len(r.results["runs"]), 1, variable)
            run = r.results["runs"][0]
            self.assertIsNone(run["cost_usd"], variable)  # never list price
            self.assertIsNone(run["new_tokens"], variable)
            self.assertEqual(run["cost_note"], "kinds not reported")
            self.assertIn("could not be estimated", r.results["stopped"])
            report = (r.out / "report.md").read_text()
            self.assertIn("Stopped after PR #7", report)
            self.assertNotIn("Pass:", report)
            self.assertNotIn("Fail:", report)
            self.assertIn("kinds not reported", report)

    def test_excluded_paths_in_the_answer_are_dropped_before_scoring(self):
        r = self.rehearse()
        r.env["FAKE_ANSWERS"] = json.dumps(
            {
                "with": [
                    M + "Seven.java",
                    "docs/x.md",
                    "mod/src/test/java/a/XTest.java",
                    "README.md",
                    "dolphinscheduler-ui/src/a.xml",
                ],
                "without": [],
            }
        )
        r.options.condition = "with"
        r.run()
        seven = next(x for x in r.results["runs"] if x["pr"] == 7)
        self.assertEqual(seven["files"], [M + "Seven.java"])

    def test_an_answer_of_more_than_15_paths_scores_zero(self):
        r = self.rehearse()
        r.env["FAKE_ANSWERS"] = json.dumps(
            {
                "with": [M + "Seven.java"] + [f"s/F{i}.java" for i in range(15)],
                "without": [],
            }
        )
        r.options.condition = "with"
        r.run()
        seven = next(x for x in r.results["runs"] if x["pr"] == 7)
        self.assertEqual((seven["f1"], seven["parsed"]), (0.0, False))

    def test_without_the_knowledge_base_nothing_is_passed_and_nothing_is_found(self):
        r = self.rehearse()
        r.options.condition = "without"
        r.run()
        for seen in r.seen:
            self.assertIsNone(seen["knowledge"])
            self.assertIsNone(seen["index"])
            self.assertNotIn("--knowledge", seen["argv"])
            self.assertNotIn("--index", seen["argv"])
            self.assertFalse(seen["repo_has_knowledge"])

    def test_the_with_condition_points_outside_the_case_folder_and_hides_the_cases(
        self,
    ):
        r = self.rehearse()
        r.options.condition = "with"
        r.run()
        for seen in r.seen:
            self.assertNotIn(seen["cwd"], seen["knowledge"])
            self.assertNotIn(seen["cwd"], seen["index"])
            self.assertEqual(seen["knowledge_files"], ["README.md", "components.md"])
            self.assertEqual(seen["index_files"], ["manifest.json", "uses.jsonl"])
            self.assertFalse(seen["repo_has_knowledge"])
            self.assertNotIn("cases.md", " ".join(seen["files"]))
            self.assertEqual(seen["commits"], "1")
            joined = " ".join(seen["argv"])
            self.assertNotIn("Seven.java", joined)
            self.assertNotIn("cases.md", joined)

    def test_no_secret_like_environment_variable_reaches_the_command(self):
        r = self.rehearse()
        r.run()
        for seen in r.seen:
            self.assertNotIn("LIVE_ANTHROPIC_API_KEY", seen["env_names"])
        self.assertNotIn("sk-should-never", json.dumps(r.results))

    def test_the_projection_stops_a_run_that_cannot_finish_inside_the_limit(self):
        # $1 per 1M input tokens: a case (two runs) costs $2, three cases $6.
        r = self.rehearse(tokens="1000000,0", max_cost="5")
        self.assertIsInstance(r.run(), str)
        results = r.results
        # After one case: $2 spent + $2 a case x 2 cases left = $6, over $5.
        self.assertEqual({x["pr"] for x in results["runs"]}, {7})
        self.assertIn("can't finish inside the limit", results["stopped"])
        self.assertIn("$2.0000 spent over 1 cases", results["stopped"])
        self.assertIn("$6.0000", results["stopped"])
        report = (r.out / "report.md").read_text()
        self.assertIn("No verdict: the spending limit stopped the run.", report)
        self.assertIn("can't finish inside the limit", report)
        self.assertNotIn("Pass:", report)

    def test_the_key_s_own_usage_counts_against_the_limit_and_only_ever_stops_earlier(self):
        key = "a" * 16
        plain = self.rehearse(tokens="1000000,0", max_cost="10")
        plain.run()
        self.assertEqual(len(plain.results["runs"]), 6)
        self.assertNotIn("key_usage", plain.results)  # no reading: nothing is added
        # Readings that do not move: the run is the plain run.
        still = self.rehearse(tokens="1000000,0", max_cost="10")
        still.env["FAKE_READINGS"] = ",".join(f"{key}=1.00" for _ in range(9))
        still.run()
        self.assertEqual(len(still.results["runs"]), 6)
        self.assertIsNone(still.results["stopped"])
        self.assertEqual(still.results["key_usage"]["movement_usd"], "0.00")
        # The other half spends on the same key: it moves $9.50 while this half's own
        # runs cost $2 a case. The case holds are the usual ones; the total stops it.
        busy = self.rehearse(tokens="1000000,0", max_cost="10")
        busy.env["FAKE_READINGS"] = f"{key}=1.00,{key}=1.00,{key}=10.50,{key}=10.50"
        busy.run()
        results = busy.results
        self.assertEqual({x["pr"] for x in results["runs"]}, {7})
        self.assertIn("The key's own usage since the run began ($9.5000)", results["stopped"])
        self.assertIn("though this run's own requests came to $2.0000", results["stopped"])
        self.assertEqual(results["key_usage"]["movement_usd"], "9.50")
        report = (busy.out / "report.md").read_text()
        self.assertIn("including other runs on it", report)
        # A handed-in start lowers the bar, a failing reading is noted once.
        handed = self.rehearse(tokens="1000000,0", max_cost="10", key_start=f"{key}=0.00")
        handed.env["FAKE_READINGS"] = f"{key}=1.00,{key}=5.00,{key}=9.50"
        handed.run()
        self.assertEqual(handed.results["key_usage"]["start"][0]["usd"], "0.00")
        self.assertIn("The key's own usage since the run began", handed.results["stopped"])
        failing = self.rehearse(tokens="1000000,0", max_cost="10")
        failing.env["FAKE_READINGS"] = f"{key}=1.00,fail,fail,fail,fail,fail,fail"
        failing.run()
        self.assertEqual(len(failing.results["runs"]), 6)
        self.assertEqual(len(failing.results["key_usage"]["notes"]), 1)

    def test_the_unexplained_figure_is_stored_only_when_every_sender_was_read(self):
        with unittest.mock.patch.object(kb.key_movement, "COMPARISON_BUILT", True):
            self.check_the_unexplained_figure()
        # Shipped switched off: nothing is stored or shown, whatever the readings.
        key = "a" * 16
        off = self.rehearse(tokens="1000000,0", max_cost="10")
        off.env["FAKE_COUNT_REQUESTS"] = "1"
        off.env["FAKE_READINGS"] = f"{key}=1.00,{key}=1.00,{key}=10.50,{key}=10.50"
        off.run()
        usage = off.results["key_usage"]
        self.assertIsNone(usage["unexplained_usd"])
        self.assertEqual(usage["not_compared_reason"], kb.key_movement.SWITCHED_OFF)
        text = (off.out / "report.md").read_text()
        self.assertIn("The key's own usage moved $9.5000 during the run", text)
        self.assertNotIn("explain", text.split("The key's own usage moved")[1].split("\n")[0])
        self.assertNotIn("not compared", text)

    def check_the_unexplained_figure(self):
        key = "a" * 16
        # The key moves $9.50 while the two runs of the first case cost $2 between them.
        busy = self.rehearse(tokens="1000000,0", max_cost="10")
        busy.env["FAKE_COUNT_REQUESTS"] = "1"
        busy.env["FAKE_READINGS"] = f"{key}=1.00,{key}=1.00,{key}=10.50,{key}=10.50"
        busy.run()
        usage = busy.results["key_usage"]
        self.assertEqual(usage["unexplained_usd"], "7.50")
        self.assertIsNone(usage["not_compared_reason"])
        # The last reading failed: the half has no end, so nothing is compared, and why.
        lost = self.rehearse(tokens="1000000,0", max_cost="10")
        lost.env["FAKE_COUNT_REQUESTS"] = "1"
        lost.env["FAKE_READINGS"] = f"{key}=1.00,{key}=2.00,fail,fail,fail,fail,fail"
        lost.run()
        usage = lost.results["key_usage"]
        self.assertIsNone(usage["unexplained_usd"])
        self.assertEqual(usage["not_compared_reason"], "the with+without half has no reading at its end")
        self.assertIn(
            "The key's usage was not compared with this run's requests: the with+without "
            "half has no reading at its end.",
            (lost.out / "report.md").read_text(),
        )

    def test_the_hold_before_a_case_stops_on_the_key_when_the_projection_does_not(self):
        key = "a" * 16
        r = self.rehearse(tokens="1000000,0", max_cost="10")
        # Readings: the start, then after each of the four runs of two cases. The key
        # has moved $7.80 by the end of the second case. Today: $4 spent, $2.50 held back
        # for the third case: fine. The projection (7.80 + 2 for the one case left) is
        # inside $10, but 7.80 + 2.50 held back is not.
        r.env["FAKE_READINGS"] = f"{key}=1.00,{key}=1.00,{key}=1.00,{key}=1.00,{key}=8.80"
        r.run()
        results = r.results
        self.assertEqual({x["pr"] for x in results["runs"]}, {7, 6})
        self.assertEqual(
            results["stopped"],
            "Stopped before PR #3: the key's own usage since the run began ($7.8000) plus "
            "$2.5000 held back for the next case (25% over the dearest case so far) would "
            "pass the spending limit $10.0000, though this run's own requests came to $4.0000.",
        )

    def test_a_start_before_the_build_is_kept_only_when_the_flag_says_so(self):
        import argparse

        key = "a" * 16
        parsed = kb.add_arguments(argparse.ArgumentParser()).parse_args(
            ["--start-before-build", "--key-start", f"{key}=0.50"]
        )
        self.assertTrue(parsed.start_before_build)
        self.assertEqual(parsed.key_start, [f"{key}=0.50"])
        seen = []
        original = kb.key_movement.Watch

        def recording(handed=None):
            watch = original(handed)
            seen.append(watch)
            return watch

        for flag in (False, True):
            r = self.rehearse(tokens="1000000,0", max_cost="15", key_start=f"{key}=0.50")
            r.options.start_before_build = flag
            r.env["FAKE_READINGS"] = ",".join(f"{key}=1.00" for _ in range(7))
            with unittest.mock.patch.object(kb.key_movement, "Watch", recording):
                r.run()
            self.assertIs(seen[-1].before_build, flag)
            usage = r.results["key_usage"]
            self.assertEqual(usage.get("before_build"), True if flag else None)
        # Without a handed-in start the flag means nothing: the start came after the build.
        r = self.rehearse(tokens="1000000,0", max_cost="15")
        r.options.start_before_build = True
        r.env["FAKE_READINGS"] = ",".join(f"{key}=1.00" for _ in range(7))
        r.run()
        self.assertNotIn("before_build", r.results["key_usage"])

    def test_the_reading_requests_are_exactly_the_ones_needed(self):
        key = "a" * 16

        def asked(readings):
            r = self.rehearse(tokens="1000000,0", max_cost="15")
            r.env["FAKE_READINGS"] = readings
            r.env["FAKE_READING_LOG"] = str(r.root / "reading.log")
            r.run()
            log = r.root / "reading.log"
            return (
                [] if not log.is_file() else
                ["--project" in json.loads(line) for line in log.read_text().splitlines()]
            )

        # Setting off: one request, at the start. Reading on: the start and one after each
        # of the six runs, with the project worked out once, by the first only.
        self.assertEqual(asked("off"), [False])
        self.assertEqual(asked(",".join(f"{key}=1.00" for _ in range(7))), [False] + [True] * 6)
        # The key changes after the first run: asked once more, then never again.
        self.assertEqual(asked(f"{key}=1.00," + ",".join(f"{'b' * 16}=1.00" for _ in range(6))),
                         [False, True])
        self.assertEqual(asked("fail"), [False])  # the start failed: the model is lost

    def test_a_run_that_can_finish_is_not_stopped_by_the_projection(self):
        r = self.rehearse(tokens="1000000,0", max_cost="10")
        r.run()
        self.assertEqual(len(r.results["runs"]), 6)
        self.assertIsNone(r.results["stopped"])
        self.assertEqual(
            kb.projection_stop([], {"pr": 1}, 3, 0, Decimal(1)), None
        )  # nothing spent yet

    def test_the_25_percent_rule_still_stops_a_case_near_the_end(self):
        # Three cases at $2 projects to $6, inside $6.2; but before the third the
        # estimate is $4 + 1.25 x $2 = $6.50.
        r = self.rehearse(tokens="1000000,0", max_cost="6.2")
        r.run()
        self.assertEqual({x["pr"] for x in r.results["runs"]}, {7, 6})
        self.assertIn("Stopped before PR #3", r.results["stopped"])
        self.assertIn("25% over the dearest case", r.results["stopped"])
        r = self.rehearse(tokens="1000000,0", max_cost="6.5")  # exactly enough
        r.run()
        self.assertEqual({x["pr"] for x in r.results["runs"]}, {7, 6, 3})
        self.assertIsNone(r.results["stopped"])

    def test_the_first_case_is_assumed_to_cost_fifty_cents_and_the_margin_is_25_percent(
        self,
    ):
        # The first case needs 1.25 x $0.50 = $0.625 of room.
        r = self.rehearse(tokens="1000000,0", max_cost="0.6")
        r.run()
        self.assertEqual(r.results["runs"], [])
        self.assertIn("Stopped before PR #7", r.results["stopped"])
        self.assertIn("25% over the dearest case", r.results["stopped"])

    def test_the_limit_reached_exactly_also_stops(self):
        r = self.rehearse(tokens="1000000,0", max_cost="2")
        r.run()
        self.assertEqual(len(r.results["runs"]), 2)

    def test_the_limit_fails_closed_when_a_cost_cannot_be_estimated(self):
        r = self.rehearse()
        r.env["FAKE_SILENT"] = "1"
        r.run()
        self.assertEqual(len(r.results["runs"]), 1)
        self.assertIn("could not be estimated", r.results["stopped"])

    def test_a_run_with_no_limit_is_refused(self):
        r = self.rehearse()
        r.options.max_cost = None
        with self.assertRaises(kb.BacktestError):
            r.run()
        r = self.rehearse()
        r.options.max_cost = Decimal("25.01")
        with self.assertRaises(kb.BacktestError):
            r.run()
        self.assertFalse(r.log.exists())

    def test_the_run_says_its_expected_cost_and_limit_first(self):

        r = self.rehearse()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            r.run()
        first = out.getvalue().splitlines()[0]
        self.assertTrue(first.startswith("Expected cost about $"), first)
        self.assertIn("stops at $15.0000", first)

    def test_failed_runs_give_no_verdict_and_show_their_exit_status(self):
        r = self.rehearse()
        r.env["FAKE_EXIT"] = "3"
        r.run()
        report = (r.out / "report.md").read_text()
        self.assertIn("6 runs failed or timed out, so there is no verdict.", report)
        self.assertNotIn("Pass:", report)
        self.assertNotIn("Fail:", report)
        self.assertIn("| Exit |", report)
        self.assertTrue(all(x["exit_status"] == 3 for x in r.results["runs"]))

    def test_the_answer_is_read_only_from_the_final_text_not_tool_output(self):
        r = self.rehearse()
        r.options.condition = "with"
        r.run()
        for run in r.results["runs"]:
            self.assertNotIn("from_tool_output.py", run["files"])

    def test_questions_are_counted_once_per_call_with_their_answer_size(self):
        r = self.rehearse()
        r.run()
        for run in r.results["runs"]:
            questions = run["questions"]
            if run["condition"] == "without":
                self.assertEqual(run["knowledge_calls"], 0)
                self.assertTrue(all(v["calls"] == 0 for v in questions.values()))
                continue
            self.assertEqual(questions["kb_uses"], {"calls": 2, "chars": 120})
            self.assertEqual(questions["kb_touches"], {"calls": 1, "chars": 400})
            self.assertEqual(questions["kb_tests_for"], {"calls": 0, "chars": 0})
            self.assertEqual(run["knowledge_calls"], 3)
        report = (r.out / "report.md").read_text()
        self.assertIn("Knowledge tools used in 3 of 3 cases.", report)

    def test_tool_names_match_by_their_end_and_other_tools_are_ignored(self):
        event = lambda name, i: json.dumps(
            {
                "type": "tool_use",
                "part": {"id": i, "tool": name, "state": {"output": "ab"}},
            }
        )
        out = "\n".join(
            [
                event("keeplane_knowledge_kb_uses", "1"),
                event("kb_touches", "2"),
                event("grep", "3"),
                event("keeplane_knowledge_other_kb_usesx", "4"),
            ]
        )
        usage = kb.tool_usage(out)
        self.assertEqual(usage["kb_uses"], {"calls": 1, "chars": 2})
        self.assertEqual(usage["kb_touches"], {"calls": 1, "chars": 2})
        self.assertEqual(sum(v["calls"] for v in usage.values()), 2)

    def test_the_with_condition_needs_both_flags_and_a_working_server(self):
        for variable in (
            "FAKE_NO_FLAG",
            "FAKE_NO_INDEX_FLAG",
            "FAKE_NO_SERVER",
            "FAKE_FOUR_TOOLS",
        ):
            r = self.rehearse()
            r.env[variable] = "1"
            with self.assertRaises(kb.BacktestError, msg=variable):
                r.run()
            self.assertFalse(r.log.exists(), variable)

    def test_the_without_condition_does_not_need_the_server(self):
        r = self.rehearse()
        r.env["FAKE_NO_SERVER"] = "1"
        r.options.condition = "without"
        self.assertIsInstance(r.run(), str)

    def test_preflight_lists_the_tools_the_flags_of_this_run_give(self):
        for trimming, cache, wanted in (
            ("off", "off", ()),
            ("on", "on", ("recall", "read", "search")),
            ("on", "off", ("recall",)),
        ):
            r = self.rehearse(trimming=trimming, result_cache=cache)
            with contextlib.redirect_stdout(io.StringIO()) as printed:
                r.run()
            [line] = [x for x in printed.getvalue().splitlines() if x.startswith("Knowledge server")]
            self.assertIn(f"trimming {trimming}, result cache {cache}", line)
            self.assertIn("kb_locate", line)
            for name in ("recall", "read", "search"):
                self.assertEqual(name in line.split(": ", 1)[1].split(", "), name in wanted, (line, name))

    def test_the_with_condition_is_refused_when_knowledge_layers_is_off(self):
        r = self.rehearse()
        r.env["FAKE_LAYERS_OFF"] = "1"
        with self.assertRaises(kb.BacktestError) as raised:
            r.run()
        self.assertIn("knowledge_layers", str(raised.exception))
        self.assertFalse(r.log.exists())  # no case was started

    def test_every_with_case_requires_the_tools_and_the_report_counts_them(self):
        r = self.rehearse()
        r.run()
        for seen in r.seen:
            if seen["knowledge"]:
                self.assertIn("--require-knowledge-tools", seen["argv"])
            else:
                self.assertNotIn("--require-knowledge-tools", seen["argv"])
        for run in r.results["runs"]:
            self.assertEqual(run["knowledge_offered"], 7 if run["condition"] == "with" else None)
        report = (r.out / "report.md").read_text()
        self.assertIn("Knowledge tools offered in 3 of 3 cases.", report)
        self.assertLess(report.index("Knowledge tools offered"), report.index("Knowledge tools used"))

    def test_tools_not_offered_stops_the_job_after_the_first_case(self):
        r = self.rehearse()
        r.env["FAKE_NOT_OFFERED"] = "1"
        r.run()
        runs = r.results["runs"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["not_run"], "the knowledge tools were not offered to the model")
        self.assertIn("Stopped after PR", r.results["stopped"])
        self.assertEqual(len(r.seen), 1)

    def test_an_index_built_at_another_commit_is_refused(self):
        r = self.rehearse()
        write(r.index, "manifest.json", json.dumps({"commit": "0" * 40}))
        with self.assertRaises(kb.BacktestError):
            r.run()
        self.assertFalse(r.log.exists())
        r = self.rehearse()
        write(r.index, "manifest.json", "{}")
        with self.assertRaises(kb.BacktestError):
            r.run()
        r = self.rehearse()
        write(r.index, "manifest.json", json.dumps({"commit": r.base[:12]}))
        with self.assertRaises(kb.BacktestError):  # a prefix is not the commit
            r.run()

    def test_a_model_without_a_list_price_starts_nothing(self):
        r = self.rehearse()
        r.options.model = "claude-unknown"
        with self.assertRaises(kb.BacktestError):
            r.run()
        self.assertFalse(r.log.exists())

    def test_a_model_whose_price_row_lacks_a_cache_rate_starts_nothing(self):
        for price in (("1", "1", "1.25", None), ("1", "1", None, None)):
            r = self.rehearse(price=price)
            with self.assertRaises(kb.BacktestError) as caught:
                r.run()
            self.assertIn("no cache read rate", str(caught.exception))
            self.assertFalse(r.log.exists())

    def test_the_with_condition_needs_a_knowledge_base_and_an_index(self):
        for name in ("knowledge", "index"):
            r = self.rehearse()
            setattr(r.options, name, None)
            with self.assertRaises(kb.BacktestError):
                r.run()

    def test_the_output_folder_cannot_be_inside_the_repo(self):
        r = self.rehearse()
        r.options.out = r.repo / "out"
        with self.assertRaises(kb.BacktestError):
            r.run()

    @unittest.skipUnless(os.geteuid() == 0, "root only")
    def test_as_root_the_run_refuses_without_saying_where_it_is(self):
        r = self.rehearse()
        r.options.keep_privileges = False
        with self.assertRaises(kb.BacktestError):
            r.run()


class CaseCapTests(unittest.TestCase):
    """A cost cap on each case: a case stopped at it is reported as that (KBT-CAP)."""

    def rehearse(self, cap="1", **kw):
        r = Rehearsal(self, {"with": [], "without": []}, **kw)
        r.options.condition = "with"
        r.options.max_case_usd = None if cap is None else Decimal(cap)
        return r

    def test_the_cap_and_the_run_prices_reach_each_case_command(self):
        r = self.rehearse()
        r.run()
        for seen in r.seen:
            argv = seen["argv"]
            self.assertEqual(argv[argv.index("--max-usd") + 1], "1")
            # New, write, read and output, per million: the run's own price list.
            self.assertEqual(argv[argv.index("--cost-rates") + 1], "1,1.25,0.1,1")
        none = self.rehearse(cap=None)
        none.run()
        for seen in none.seen:
            self.assertNotIn("--max-usd", seen["argv"])
            self.assertNotIn("--cost-rates", seen["argv"])
        self.assertIsNone(none.results["max_case_usd"])
        self.assertEqual(r.results["max_case_usd"], "1")

    def test_a_share_of_65_cents_with_a_cap_of_20_cents_runs_all_cases_at_5_cents(self):
        # Run 50680994402: the margin assumed a first case costs $0.50 and stopped the job
        # after one cheap case. Held back is the cap plus 25% ($0.25), not the floor.
        r = self.rehearse(cap="0.20", tokens="50000,0", max_cost="0.65")
        r.options.condition = "without"
        r.run()
        self.assertEqual(len(r.results["runs"]), 3)
        self.assertIsNone(r.results["stopped"])
        self.assertEqual(Decimal(r.results["runs"][0]["cost_usd"]), Decimal("0.05"))
        self.assertIsNone(
            kb.projection_stop(r.results["runs"], {"pr": 3}, 3, 3, Decimal("0.65"))
        )

    def test_with_a_cap_the_hold_is_the_cap_and_the_message_names_that_rule(self):
        r = self.rehearse(cap="0.20", tokens="150000,0", max_cost="0.45")
        r.options.condition = "without"
        r.run()
        self.assertEqual(len(r.results["runs"]), 2)
        self.assertIn("Stopped before PR #3", r.results["stopped"])
        self.assertIn("$0.3000 plus $0.2500 held back", r.results["stopped"])
        self.assertIn("the case cost cap plus an allowance for requests in flight", r.results["stopped"])
        self.assertIn("$0.4500", r.results["stopped"])

    def test_the_hold_rules(self):
        D = Decimal
        self.assertEqual(kb.case_hold(D("0.0454"), D("0.20"))[0], D("0.25"))
        self.assertEqual(kb.case_hold(D("0.6"), D("0.20"))[0], D("0.25"))  # not a dearer case
        self.assertEqual(kb.case_hold(D("0.6"), None), (D("0.75"), kb.OPEN_RULE))  # no cap
        self.assertEqual(kb.case_hold(D(0), None)[0], D("0.625"))
        self.assertEqual(kb.case_hold(D(0), D("0.20"))[1], kb.CAP_RULE)

    def test_the_allowance_follows_the_most_a_case_passed_its_cap_by(self):
        D = Decimal
        cheap = [{"pr": 1, "condition": "without", "cost_usd": "0.19"}]
        over = [{"pr": 1, "condition": "without", "cost_usd": "0.50"}]
        charged = [dict(over[0], charged=True)]
        self.assertEqual(kb.room_for_next(cheap, D("0.20"))[0], D("0.25"))
        # $0.50 against a cap of $0.20 passed it by $0.30: held back is cap + that.
        self.assertEqual(kb.room_for_next(over, D("0.20"))[0], D("0.50"))
        # A case charged by estimate is no measured overshoot.
        self.assertEqual(kb.room_for_next(charged, D("0.20"))[0], D("0.25"))
        self.assertEqual(kb.room_for_next(over, None)[0], D("0.625"))
        # A smaller overshoot than 25% of the cap changes nothing.
        small = [{"pr": 1, "condition": "without", "cost_usd": "0.21"}]
        self.assertEqual(kb.room_for_next(small, D("0.20"))[0], D("0.25"))

    def test_two_conditions_in_one_job_hold_the_cap_for_each(self):
        D = Decimal
        self.assertEqual(kb.case_hold(D(0), D("0.20"), 2)[0], D("0.50"))
        self.assertEqual(kb.case_hold(D(0), D("0.20"), 1, D("0.30"))[0], D("0.50"))

    def test_the_plan_budgets_every_case_at_its_cap(self):
        prices, model = kb.Prices(self.rehearse().prices), "claude-test"
        D = Decimal
        # Limit $0.60, cap $0.20, three cases: the cases could cost $0.19 each, and the job
        # would stop before the third (0.38 + 0.25 > 0.60), so the plan refuses it.
        with self.assertRaises(kb.BacktestError) as refused:
            kb.plan_budget(D("0.60"), False, prices, model, 3, "without", D("0.20"))
        self.assertIn("room for $0.6500 before its last case", str(refused.exception))
        # The nearest accepted limit is $0.65, and it runs all three cases at $0.19.
        plan = kb.plan_budget(D("0.65"), False, prices, model, 3, "without", D("0.20"))
        self.assertEqual(plan["job_share"], "0.65")
        r = self.rehearse(cap="0.20", tokens="190000,0", max_cost="0.65")
        r.options.condition = "without"
        r.run()
        self.assertEqual(len(r.results["runs"]), 3)
        self.assertIsNone(r.results["stopped"])

    def test_the_limit_the_plan_needs_for_three_cases_at_a_cap_of_20_cents(self):
        prices, model = kb.Prices(self.rehearse().prices), "claude-test"
        D = Decimal
        # Two jobs and the $0.50 build reserve: a limit of $1.80 gives each job $0.65.
        plan = kb.plan_budget(D("1.80"), False, prices, model, 3, "both", D("0.20"))
        self.assertEqual(plan["job_share"], "0.65")
        with self.assertRaises(kb.BacktestError):
            kb.plan_budget(D("1.79"), False, prices, model, 3, "both", D("0.20"))

    def test_a_build_that_could_pass_its_reserve_is_refused_before_it_starts(self):
        prices, model = kb.Prices(self.rehearse().prices), "claude-test"
        kb.plan_budget(Decimal(25), False, prices, model)  # the shipped allowance fits
        with unittest.mock.patch.object(kb, "BUILD_OUTPUT_TOKENS", 10_000_000):
            with self.assertRaises(kb.BacktestError) as refused:
                kb.plan_budget(Decimal(25), False, prices, model)
            self.assertIn("could pass its reserve of $0.5000", str(refused.exception))
            # Without a build there is nothing to refuse.
            kb.plan_budget(Decimal(25), False, prices, model, condition="without")

    def test_the_allowance_at_three_dollars_per_million_output_tokens_fits_the_reserve(self):
        self.assertEqual(kb.BUILD_OUTPUT_TOKENS, 800 + 3200 + 12800)
        prices = kb.Prices(self.rehearse().prices)
        row = prices.rows["claude-test"]
        with unittest.mock.patch.dict(row, {"output": Decimal(3), "new": Decimal(1), "write": Decimal(1)}):
            cost = kb.build_allowance_cost(prices, "claude-test")
            self.assertEqual(cost, Decimal("0.0624"))  # 12,000 in at $1 and 16,800 out at $3
            kb.check_build_allowance(prices, "claude-test")
        with unittest.mock.patch.dict(row, {"output": Decimal(50), "new": Decimal(10), "write": Decimal(10)}):
            with self.assertRaises(kb.BacktestError):
                kb.check_build_allowance(prices, "claude-test")

    def test_the_build_constants_match_the_build(self):
        from components.cli import knowledge_build as build

        self.assertEqual(kb.BUILD_OUTPUT_TOKENS, build.OVERVIEW_OUTPUT_BUDGET)

    def test_a_capped_case_and_a_timed_out_one_are_counted_as_offered_the_tools(self):
        r = self.rehearse(tokens="1000,200")
        r.env["FAKE_CAP_CALLS"] = "2"
        r.env["FAKE_CAP_RECORDS"] = "500000,1000"
        r.env["FAKE_TIMEOUT_CALLS"] = "3"
        r.env["FAKE_TIMEOUT_RECORDS"] = "500000,1000"
        r.run()
        runs = r.results["runs"]
        self.assertEqual([x["exit_status"] for x in runs], [0, 125, 124])
        self.assertEqual([x["knowledge_offered"] for x in runs], [7, 7, 7])
        report = (r.out / "report.md").read_text()
        self.assertIn("Knowledge tools offered in 3 of 3 cases.", report)

    def test_a_case_that_used_a_knowledge_tool_is_never_counted_as_not_offered(self):
        # A stopped case whose line was lost: the calls it made show the tools were there.
        document = ReportTests.document(self, "with", [0.5, 0.5, 0.5])
        for run in document["runs"]:
            run["knowledge_offered"] = None
        document["runs"][2]["knowledge_calls"] = 0
        text = kb.build_report([document])
        self.assertIn("Knowledge tools offered in 2 of 3 cases.", text)

    def test_a_case_stopped_at_its_cap_is_scored_priced_and_the_job_goes_on(self):
        r = self.rehearse(tokens="1000,200")
        r.env["FAKE_CAP_CALLS"] = "2"
        r.env["FAKE_CAP_RECORDS"] = "500000,1000"
        r.run()
        runs = r.results["runs"]
        self.assertEqual(len(runs), 3)  # the next case still ran
        capped = runs[1]
        self.assertEqual(capped["exit_status"], 125)
        self.assertTrue(capped["capped"])
        self.assertNotIn("timed_out", capped)
        self.assertNotIn("not_run", capped)
        self.assertEqual(capped["cost_cap"], "1")
        # Scored as an answer with no files, by the rule of a case that timed out.
        self.assertEqual((capped["files"], capped["parsed"], capped["f1"]), ([], False, 0.0))
        # What it recorded is its cost, and it counts in the run's spending.
        self.assertEqual(Decimal(capped["cost_usd"]), Decimal("0.501"))
        self.assertEqual(capped["priced_as"], kb.PRICED_USAGE)
        self.assertNotIn("charged", capped)
        self.assertGreater(kb.spent(runs), Decimal("0.501"))
        self.assertIsNone(r.results["stopped"])
        self.assertEqual(runs[2]["exit_status"], 0)
        self.assertNotIn("capped", runs[0])
        self.assertNotIn("capped", runs[2])

    def test_a_capped_case_is_named_in_the_table_and_in_its_own_section(self):
        r = self.rehearse()
        r.env["FAKE_CAP_CALLS"] = "2"
        r.env["FAKE_CAP_RECORDS"] = "500000,1000"
        r.run()
        report = (r.out / "report.md").read_text()
        capped = r.results["runs"][1]
        self.assertIn("no files (stopped at its cost cap of $1.0000)", report)
        self.assertIn("## Cases stopped at their cost cap", report)
        self.assertIn(
            f"| #{capped['pr']} | with | 125 | {capped['seconds']} | $1.0000 "
            f"| $0.5010 | {kb.PRICED_USAGE} |",
            report,
        )
        self.assertIn("so a case can pass its cap", report.replace("\n", " "))
        self.assertIn("Each case was capped at $1.0000", report)
        self.assertNotIn("## Cases that timed out", report)
        self.assertNotIn("not run:", report)

    def test_a_capped_case_with_no_usage_is_charged_like_a_timed_out_one(self):
        r = self.rehearse(tokens="1000000,0")
        r.env["FAKE_CAP_CALLS"] = "3"
        r.run()
        third = r.results["runs"][2]
        self.assertTrue(third["capped"] and third["charged"])
        self.assertEqual(third["priced_as"], kb.PRICED_DEAREST)
        self.assertEqual(Decimal(third["cost_usd"]), Decimal(1))

    def test_exit_125_without_a_cap_is_an_ordinary_failure(self):
        r = self.rehearse(cap=None)
        r.env["FAKE_CAP_CALLS"] = "2"
        r.env["FAKE_CAP_RECORDS"] = "500000,1000"
        r.run()
        failed = r.results["runs"][1]
        self.assertEqual(failed["exit_status"], 125)
        self.assertNotIn("capped", failed)
        self.assertNotIn("cost_cap", failed)

    def test_a_capped_case_gives_a_verdict_like_a_priced_timeout_and_says_so(self):
        capped = dict(
            run_record(1, "with", 0.0, 1000, exit_status=125),
            capped=True, cost_cap="1", cost_usd="0.5010", priced_as=kb.PRICED_USAGE,
        )
        good = [run_record(2, "with", 1.0, 1000)]
        without = [run_record(1, "without", 0.0, 2000), run_record(2, "without", 1.0, 2000)]
        passed, text = kb.pass_mark([capped, *good], without, 2)
        self.assertIsNotNone(passed, text)
        self.assertIn("1 cost-capped case was scored as an answer with no files", text)
        plain = {k: v for k, v in capped.items() if k != "capped"}
        passed, text = kb.pass_mark([plain, *good], without, 2)
        self.assertIsNone(passed)

    def test_the_cap_is_part_of_the_kept_runs_key(self):
        r = self.rehearse(cap=None)
        options = kb.with_defaults(r.options)
        uncapped = kb.baseline_key(options, ["claude-test"])
        self.assertIsNone(uncapped["case_cost_cap"])
        options.max_case_usd = Decimal("0.5")
        capped = kb.baseline_key(options, ["claude-test"])
        self.assertEqual(capped["case_cost_cap"], "0.5")
        differing = [k for k in capped if capped[k] != uncapped.get(k)]
        self.assertEqual(differing, ["case_cost_cap"])
        # A key written before the cap existed reads as no cap.
        old = {k: v for k, v in uncapped.items() if k != "case_cost_cap"}
        self.assertEqual(old.get("case_cost_cap"), uncapped["case_cost_cap"])
        self.assertNotEqual(old.get("case_cost_cap"), capped["case_cost_cap"])
        self.assertEqual(kb.key_fields({}, old)["case_cost_cap"], "none")
        self.assertEqual(kb.key_fields({"max_case_usd": "0.5"}, {})["case_cost_cap"], "0.5")
        self.assertIn(("Per-case cost cap ($)", "case_cost_cap"), kb.COMPARED_FIELDS)

    def test_the_same_cap_spelled_differently_is_the_same_key(self):
        r = self.rehearse(cap=None)
        options = kb.with_defaults(r.options)
        keys = []
        for spelling in ("0.5", "0.50", "0.500"):
            options.max_case_usd = Decimal(spelling)
            keys.append(kb.baseline_key(options, ["claude-test"])["case_cost_cap"])
        self.assertEqual(set(keys), {"0.5"})
        self.assertEqual(kb.cap_text_of(Decimal("10")), "10")

    def test_results_with_different_caps_are_not_combined(self):
        a = {"model": "m", "runs": [], "conditions": [], "max_case_usd": "1"}
        b = dict(a, max_case_usd=None)
        with self.assertRaises(kb.BacktestError):
            kb.merge_documents([a, b])
        self.assertEqual(kb.merge_documents([a, dict(a)])["max_case_usd"], "1")

    def test_the_cap_must_be_above_zero_and_not_above_the_limit(self):
        for bad in ("0", "-1", "abc", "NaN", "Infinity", "20"):
            with self.subTest(cap=bad), self.assertRaises(kb.BacktestError):
                kb.check_case_cap(bad, Decimal(15))
        self.assertIsNone(kb.check_case_cap(None, Decimal(15)))
        self.assertEqual(kb.check_case_cap("15", Decimal(15)), Decimal(15))
        r = self.rehearse(cap="16")
        with self.assertRaises(kb.BacktestError):
            r.run()
        self.assertEqual(r.seen if r.log.exists() else [], [])

    def test_the_plan_counts_no_case_above_its_cap(self):
        prices, model = kb.Prices(self.rehearse().prices), "claude-test"
        plain = kb.plan_budget(Decimal(25), False, prices, model)
        capped = kb.plan_budget(Decimal(25), False, prices, model, case_cap=Decimal("0.05"))
        self.assertLess(Decimal(capped["expected_cost"]), Decimal(plain["expected_cost"]))
        each = Decimal(capped["expected_per_condition"]["with"])
        self.assertEqual(each, Decimal("0.05") * kb.CASE_COUNT)
        # A cap above the whole limit, or above a job's share, is refused.
        for cap in (Decimal(26), Decimal("12.26")):
            with self.subTest(cap=cap), self.assertRaises(kb.BacktestError):
                kb.plan_budget(Decimal(25), False, prices, model, case_cap=cap)
        # A cap that is high changes nothing.
        same = kb.plan_budget(Decimal(25), False, prices, model, case_cap=Decimal("0.6"))
        self.assertEqual(same["expected_cost"], plain["expected_cost"])
        with self.assertRaises(kb.BacktestError):
            kb.plan_budget(Decimal(25), False, prices, model, case_cap=Decimal(0))

    def test_the_command_line_reads_the_option(self):
        parsed = kb.add_arguments(argparse.ArgumentParser()).parse_args(
            ["--max-case-usd", "0.75"]
        )
        self.assertEqual(kb.with_defaults(parsed).max_case_usd, Decimal("0.75"))
        self.assertIsNone(kb.with_defaults(kb.add_arguments(argparse.ArgumentParser()).parse_args([])).max_case_usd)
        for text in (".", "abc", "1.2.3", ""):
            with self.subTest(text=text), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    kb.add_arguments(argparse.ArgumentParser()).parse_args(
                        ["--max-case-usd", text]
                    )


class TimeoutTests(unittest.TestCase):
    """ADR 031 section 9: a case that times out is priced and the job goes on."""

    def rehearse(self, **kw):
        r = Rehearsal(self, {"with": [], "without": []}, **kw)
        r.options.condition = "with"
        return r

    def expected_per_case(self, r):
        return kb.expected_cost(kb.Prices(r.prices), "claude-test", 1, "with")

    def test_a_timed_out_case_is_priced_from_the_usage_it_recorded(self):
        r = self.rehearse(tokens="1000,200")
        r.env["FAKE_TIMEOUT_CALLS"] = "2"
        r.env["FAKE_TIMEOUT_RECORDS"] = "500000,1000"
        r.run()
        timed = next(x for x in r.results["runs"] if x.get("timed_out"))
        # $1 per million for input and for output.
        self.assertEqual(Decimal(timed["cost_usd"]), Decimal("0.501"))
        self.assertEqual(timed["priced_as"], kb.PRICED_USAGE)
        self.assertNotIn("charged", timed)
        self.assertEqual(timed["exit_status"], 124)

    def test_a_timed_out_case_with_no_usage_is_charged_the_dearest_case_so_far(self):
        # Each case that finishes costs $1; the third records nothing.
        r = self.rehearse(tokens="1000000,0")
        r.env["FAKE_TIMEOUT_CALLS"] = "3"
        r.run()
        first, _, third = r.results["runs"]
        self.assertEqual(Decimal(third["cost_usd"]), Decimal(first["cost_usd"]))
        self.assertEqual(Decimal(third["cost_usd"]), Decimal(1))
        self.assertEqual(third["priced_as"], kb.PRICED_DEAREST)
        self.assertTrue(third["charged"])
        self.assertEqual(third["cost_note"], "charged: " + kb.PRICED_DEAREST)
        # The dearest is the dearest of the cases that really cost something.
        r = self.rehearse(tokens="1000000,0")
        r.env["FAKE_TIMEOUT_CALLS"] = "1,3"
        r.run()
        self.assertEqual(
            [x["priced_as"] for x in r.results["runs"] if x.get("timed_out")],
            [kb.PRICED_EXPECTED, kb.PRICED_DEAREST],
        )
        self.assertEqual(Decimal(r.results["runs"][2]["cost_usd"]), Decimal(1))

    def test_a_timed_out_first_case_is_charged_the_expected_cost_per_case(self):
        r = self.rehearse()
        r.env["FAKE_TIMEOUT_CALLS"] = "1"
        r.run()
        first = r.results["runs"][0]
        self.assertEqual(first["priced_as"], kb.PRICED_EXPECTED)
        self.assertEqual(Decimal(first["cost_usd"]), self.expected_per_case(r))
        self.assertGreater(Decimal(first["cost_usd"]), 0)
        # The same share the plan job states: the whole expected cost over the cases.
        self.assertEqual(
            self.expected_per_case(r) * 3,
            kb.expected_cost(kb.Prices(r.prices), "claude-test", 3, "with"),
        )

    def test_each_case_gets_its_own_result_cache_beside_the_checkout(self):
        # ADR 034 section 5: private to the case, outside the repo, removed with it.
        r = self.rehearse(trimming="on", result_cache="on")
        seen = []
        real = kb.run_process

        def spy(command, cwd, env, timeout, drop=False):
            if "code" in command and "--timeout" in command:  # a case, not the preflight
                folder = Path(env["KEEPLANE_RESULT_CACHE"])
                self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
                self.assertEqual(folder.parent, Path(cwd).parent)
                self.assertNotIn(Path(cwd), folder.parents)
                seen.append(folder)
            return real(command, cwd, env, timeout, drop)

        with unittest.mock.patch.object(kb, "run_process", spy):
            r.run()
        self.assertEqual(len(seen), len(set(seen)))
        self.assertGreaterEqual(len(seen), 2)
        self.assertFalse(any(folder.exists() for folder in seen))

    def test_a_case_stopped_by_the_harness_is_priced_the_same_way(self):
        r = self.rehearse()
        runner = kb.Runner(
            r.options, kb.Prices(r.prices), None, None, kb.DOLPHINSCHEDULER
        )
        record = {
            "pr": 1,
            "condition": "with",
            "exit_status": "timeout",
            "cost_usd": None,
            "cost_note": "no tokens recorded",
        }
        earlier = {"pr": 2, "condition": "with", "exit_status": 0, "cost_usd": "0.4"}
        runner.price_timeout(record, [earlier])
        self.assertEqual(Decimal(record["cost_usd"]), Decimal("0.4"))
        self.assertTrue(record["timed_out"] and record["charged"])
        done = {"pr": 3, "condition": "with", "exit_status": 0, "cost_usd": "0.2"}
        runner.price_timeout(done, [earlier])  # a finished case is left alone
        self.assertEqual(done, {**done, "cost_usd": "0.2"})
        self.assertNotIn("timed_out", done)

    def test_a_case_with_an_unmetered_request_is_partly_estimated_not_stopped(self):
        # KBT-45: counted requests keep their cost; each request without tokens is
        # charged the most one counted request has cost; the job carries on.
        r = self.rehearse()
        runner = kb.Runner(
            r.options, kb.Prices(r.prices), None, None, kb.DOLPHINSCHEDULER
        )
        earlier = {
            "pr": 2, "condition": "with", "exit_status": 0,
            "cost_usd": "0.4", "requests": 4,
        }
        record = {
            "pr": 1, "condition": "with", "exit_status": 0,
            "cost_usd": "0.3", "requests": 4, "unmetered_requests": 1,
            "cost_note": None,
        }
        runner.price_unmetered(record, [earlier])
        # Counted: 0.3 over 3 requests = 0.1 each; the dearest earlier request is
        # 0.1 too; one request is charged 0.1.
        self.assertEqual(Decimal(record["cost_usd"]), Decimal("0.4"))
        self.assertEqual(record["cost_note"], "partly estimated")
        self.assertTrue(record["charged"])
        # With nothing to go on, the case is charged like a timed-out one.
        alone = {
            "pr": 1, "condition": "with", "exit_status": 0, "cost_usd": None,
            "unmetered_requests": 2, "cost_note": "no tokens recorded",
        }
        runner.price_unmetered(alone, [])
        self.assertEqual(
            Decimal(alone["cost_usd"]), self.expected_per_case(r)
        )
        # A case with every request counted is left alone.
        whole = {"pr": 3, "condition": "with", "cost_usd": "0.2", "unmetered_requests": 0}
        runner.price_unmetered(whole, [earlier])
        self.assertEqual(whole["cost_usd"], "0.2")
        self.assertNotIn("charged", whole)

    def test_a_case_of_unknown_cost_is_not_priced_by_the_estimate(self):
        r = self.rehearse()
        runner = kb.Runner(
            r.options, kb.Prices(r.prices), None, None, kb.DOLPHINSCHEDULER
        )
        earlier = {
            "pr": 2, "condition": "with", "exit_status": 0,
            "cost_usd": "0.4", "requests": 4,
        }
        for note in ("kinds not reported", "no list price"):
            record = {
                "pr": 1, "condition": "with", "exit_status": 0, "cost_usd": None,
                "requests": 4, "unmetered_requests": 1, "cost_note": note,
            }
            runner.price_unmetered(record, [earlier])
            self.assertIsNone(record["cost_usd"])
            self.assertEqual(record["cost_note"], note)
            self.assertNotIn("charged", record)

    def test_the_projection_stop_counts_the_charge(self):
        r = self.rehearse()
        charge = self.expected_per_case(r)
        r.env["FAKE_TIMEOUT_CALLS"] = "1"
        # After one case the charge is all that was spent: it projects to three
        # times the charge, which is over a limit a cent under that.
        r.options.max_cost = (charge * 3 - Decimal("0.01")).quantize(Decimal("0.01"))
        r.run()
        self.assertEqual(len(r.results["runs"]), 1)
        self.assertIn("can't finish inside the limit", r.results["stopped"])
        self.assertIn(kb.dollars(charge) + " spent over 1 cases", r.results["stopped"])
        self.assertEqual(
            kb.spent(r.results["runs"]), Decimal(r.results["runs"][0]["cost_usd"])
        )

    def test_the_job_carries_on_after_a_timeout_and_scores_no_files(self):
        r = self.rehearse()
        r.env["FAKE_TIMEOUT_CALLS"] = "2"
        r.env["FAKE_ANSWERS"] = json.dumps({"with": [M + "Seven.java"], "without": []})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            r.run()
        runs = r.results["runs"]
        self.assertEqual(len(runs), 3)
        self.assertIsNone(r.results["stopped"])
        timed = runs[1]
        self.assertEqual(
            (timed["files"], timed["parsed"], timed["f1"], timed["recall"]),
            ([], False, 0.0, 0.0),
        )
        self.assertEqual([x.get("timed_out") for x in runs], [None, True, None])
        self.assertTrue(all(x["exit_status"] == 0 for x in (runs[0], runs[2])))
        self.assertIn("Timed out: scored as an answer with no files", out.getvalue())
        self.assertIn("carrying on", out.getvalue())

    def test_the_report_lists_a_timed_out_case_and_how_it_was_priced(self):
        r = self.rehearse(tokens="1000000,0")
        r.env["FAKE_TIMEOUT_CALLS"] = "3"
        r.run()
        report = (r.out / "report.md").read_text()
        timed = r.results["runs"][2]
        self.assertIn("## Cases that timed out", report)
        self.assertIn(
            f"| #{timed['pr']} | with | 124 | {timed['seconds']} | $1.0000 "
            f"| {kb.PRICED_DEAREST} |",
            report,
        )
        self.assertIn("no files (timed out)", report)
        self.assertIn("$1.0000 (stand-in price)", report)
        self.assertIn(
            "the totals and the spending limit count it", report.replace("\n", " ")
        )
        # A report with no timeout has no such section.
        r = self.rehearse()
        r.run()
        self.assertNotIn("timed out", (r.out / "report.md").read_text())

    def test_a_priced_timeout_does_not_remove_the_verdict_but_other_failures_do(self):
        good_with = cohort("with", [0.5, 0.5])
        without = cohort("without", [0.4, 0.4])
        timed = run_record(
            0,
            "with",
            0.0,
            1000,
            exit_status=124,
            timed_out=True,
            charged=True,
            input_tokens=None,
            new_tokens=None,
            cost_usd="0.0020",
            priced_as=kb.PRICED_DEAREST,
        )
        passed, text = kb.pass_mark([timed, good_with[1]], without, 2)
        self.assertIsNotNone(passed, text)
        self.assertIn("1 timed-out case was scored as an answer with no files", text)
        # The same record without the marks is an ordinary failed run.
        plain = {k: v for k, v in timed.items() if k not in ("timed_out", "charged")}
        passed, text = kb.pass_mark([plain, good_with[1]], without, 2)
        self.assertIsNone(passed)
        self.assertIn("1 run failed or timed out", text)
        # A timeout that could not be priced is not a case.
        timed["cost_usd"] = None
        passed, _ = kb.pass_mark([timed, good_with[1]], without, 2)
        self.assertIsNone(passed)


class BudgetTests(unittest.TestCase):
    def prices(self, tmp, input_price="1", output_price="5", write="1.25", read="0.1"):
        row = {
            "provider": "x",
            "model": "claude-test",
            "input_per_million": input_price,
            "output_per_million": output_price,
        }
        if write is not None:
            row["cache_write_per_million"] = write
        if read is not None:
            row["cache_read_per_million"] = read
        path = Path(tmp) / "p.json"
        path.write_text(json.dumps({"date": "d", "prices": [row]}))
        return kb.Prices(path)

    def test_the_limit_is_split_after_the_build_reserve(self):
        with TemporaryDirectory() as tmp:
            # $1 new, $1.25 write, $0.10 read: $0.26 a million tokens, so 20
            # cases cost $4.42 with and $6.448 without.
            prices = self.prices(tmp, "1")
            plan = kb.plan_budget("25", False, prices, "claude-test")
            self.assertEqual(plan["job_share"], "12.25")  # (25 - 0.50) / 2, to the cent
            self.assertEqual(plan["conditions"], ["with", "without"])
            self.assertEqual(plan["build_reserve"], "0.50")
            self.assertEqual(
                plan["expected_per_condition"], {"with": "4.42", "without": "6.45"}
            )
            self.assertEqual(plan["expected_cost"], "11.37")
            reused = kb.plan_budget("25", True, prices, "claude-test")
            self.assertEqual(
                reused["job_share"], "24.50"
            )  # the with job gets the whole remainder
            self.assertEqual(reused["conditions"], ["with"])
            self.assertEqual(reused["expected_cost"], "3.96")  # 3.458 + 0.50
            self.assertEqual(reused["expected_per_condition"], {"with": "3.46"})
            five = kb.plan_budget("5", True, prices, "claude-test")
            self.assertEqual(five["job_share"], "4.50")
            self.assertEqual(five["expected_cost"], "3.96")
            odd = kb.plan_budget("17.35", True, prices, "claude-test")
            self.assertEqual(odd["job_share"], "16.85")  # 17.35 - 0.50

    def test_the_expected_cost_is_the_last_measured_cost_with_the_cache_shares(self):
        self.assertEqual(kb.EXPECTED_COST_WITH, Decimal("0.85"))
        self.assertEqual(kb.EXPECTED_COST_WITHOUT, Decimal("1.24"))
        self.assertEqual(
            kb.CACHE_READ_SHARE + kb.CACHE_WRITE_SHARE + kb.NEW_INPUT_SHARE, 1
        )
        self.assertEqual(
            (kb.CACHE_READ_SHARE, kb.CACHE_WRITE_SHARE, kb.NEW_INPUT_SHARE),
            (Decimal("0.85"), Decimal("0.10"), Decimal("0.05")),
        )
        with TemporaryDirectory() as tmp:
            # claude-haiku-4-5 rates: $1 new, $1.25 write, $0.10 read.
            prices = self.prices(tmp, "1")
            with_kb = kb.expected_cost(prices, "claude-test", 20, "with")
            without = kb.expected_cost(prices, "claude-test", 20, "without")
            self.assertEqual(with_kb, Decimal("4.42"))
            self.assertEqual(without, Decimal("6.448"))
            # About 20 x (0.85 + 1.24) x 0.26 = $10.87, plus the $0.50 reserve.
            self.assertEqual(with_kb + without, Decimal("10.868"))
            plan = kb.plan_budget("25", False, prices, "claude-test")
            self.assertEqual(plan["expected_cost"], "11.37")
            self.assertEqual(plan["expected_per_condition"]["with"], "4.42")

    def test_a_limit_of_25_with_20_cases_per_condition_is_accepted(self):
        with TemporaryDirectory() as tmp:
            prices = self.prices(tmp, "1")
            plan = kb.plan_budget("25", False, prices, "claude-test", 20)
            self.assertEqual(plan["job_share"], "12.25")
            self.assertLess(Decimal(plan["expected_cost"]), Decimal(25))

    def test_a_limit_over_25_or_not_above_the_reserve_is_refused(self):
        with TemporaryDirectory() as tmp:
            prices = self.prices(tmp, "0.4")
            for bad in ("25.01", "100", "0", "-3", "1", "0.5", "abc", "NaN"):
                with self.assertRaises(kb.BacktestError, msg=bad):
                    kb.plan_budget(bad, False, prices, "claude-test")
            with self.assertRaises(kb.BacktestError) as caught:  # can't finish
                kb.plan_budget("10", False, self.prices(tmp, "1"), "claude-test")
            self.assertIn("without job", str(caught.exception))
            self.assertIn("$6.4480", str(caught.exception))
            self.assertIn("$4.75", str(caught.exception))
            with self.assertRaises(kb.BacktestError):
                kb.plan_budget("25", False, prices, "claude-unknown")

    def test_a_model_without_a_cache_read_rate_is_refused(self):
        for write, read in (("1.25", None), (None, None)):
            with TemporaryDirectory() as tmp:
                prices = self.prices(tmp, "0.4", write=write, read=read)
                with self.assertRaises(kb.BacktestError) as caught:
                    prices.require_cache_rates("claude-test")
                self.assertIn("no cache read rate", str(caught.exception))
                with self.assertRaises(kb.BacktestError):
                    kb.plan_budget("25", False, prices, "claude-test")
                with self.assertRaises(kb.BacktestError):
                    kb.expected_cost(prices, "claude-test", 20, "with")
                usage = kb.Usage(10, 1, 10, 0, 0, 0)
                self.assertIsNone(prices.cost("claude-test", usage))  # no fallback

    def test_a_missing_cache_write_rate_is_priced_at_the_input_rate(self):
        with TemporaryDirectory() as tmp:
            prices = self.prices(tmp, "0.4", write=None, read="0.1")
            prices.require_cache_rates("claude-test")
            self.assertEqual(prices.rows["claude-test"]["write"], prices.rows["claude-test"]["new"])
            self.assertIsNotNone(prices.cost("claude-test", kb.Usage(10, 1, 10, 0, 0, 0)))

    def test_the_plan_command_prints_json(self):
        with TemporaryDirectory() as tmp:
            self.prices(tmp, "0.4")
            done = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "components/cli/knowledge_backtest.py"),
                    "--plan",
                    "--max-total-usd",
                    "25",
                    "--model",
                    "claude-test",
                    "--price-list",
                    str(Path(tmp) / "p.json"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout)["job_share"], "12.25")
            done = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "components/cli/knowledge_backtest.py"),
                    "--plan",
                    "--max-total-usd",
                    "26",
                    "--model",
                    "claude-test",
                    "--price-list",
                    str(Path(tmp) / "p.json"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(done.returncode, 2)

    def test_the_build_must_stay_in_its_reserve(self):
        with TemporaryDirectory() as tmp:
            self.prices(tmp, "1000", "1000", write="1000", read="1000")
            before, after = Path(tmp) / "b.json", Path(tmp) / "a.json"
            before.write_text(json.dumps({"claude-test": [100, 10, 100, 0, 0, 0]}))
            after.write_text(
                json.dumps({"claude-test": [1100, 210, 1100, 0, 0, 0]})
            )  # $1.20
            options = argparse.Namespace(
                build_usage=(before, after),
                price_list=str(Path(tmp) / "p.json"),
                reserve=Decimal(2),
            )
            self.assertIn("$1.2000", kb.check_build_cost(options))
            options.reserve = Decimal(1)
            with self.assertRaises(kb.BacktestError):
                kb.check_build_cost(options)
            after.write_text(
                json.dumps({"claude-test": [50, 5, 50, 0, 0, 0]})
            )  # rolled over
            options.reserve = Decimal(2)
            with self.assertRaises(kb.BacktestError):
                kb.check_build_cost(options)
            # A build whose usage lacks the kinds has no real cost: never list price.
            after.write_text(
                json.dumps({"claude-test": [1100, 210, None, None, None, None]})
            )
            with self.assertRaises(kb.BacktestError):
                kb.check_build_cost(options)


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        repo, cutoff = make_history(self.root)
        cases, base, cut, drops = select(repo, cutoff, count=3)
        self.cases = cases
        self.cases_file = self.root / "cases.md"
        sel.write_cases(self.cases_file, cases, base, cut, drops=drops)
        self.truth = {
            c["pr"]: kb.scored_files(repo, c["parent_commit"], c["commit"])
            for c in cases
        }
        self.kept = self.root / "kept"
        self.kept.mkdir()
        self.harness = self.root / "harness"
        self.harness.mkdir()
        self.git("init", "-q")
        (self.root / "prices.json").write_text(
            json.dumps(
                {
                    "date": "d",
                    "prices": [
                        {
                            "provider": "x",
                            "model": "claude-test-2026",
                            "input_per_million": "1000",
                            "output_per_million": "0",
                            "cache_write_per_million": "0",
                            "cache_read_per_million": "0",
                        }
                    ],
                }
            )
        )
        self.commit_files({"components/cli/coding.py": "a = 1\n"})
        self.first = self.git("rev-parse", "HEAD")

    def git(self, *args):
        done = subprocess.run(
            [
                "git",
                "-C",
                str(self.harness),
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@t",
                *args,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    def commit_files(self, files):
        for name, text in files.items():
            path = self.harness / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")

    def options(self, **over):
        values = {
            "harness_repo": self.harness,
            "kept_commit": self.first,
            "price_list": str(self.root / "prices.json"),
            "cases": self.cases_file,
            "model": "claude-test",
            "runtime_version": "2.0.27",
            "runtime_sha256": "r" * 64,
            "harness_commit": self.first,
            "timeout": 300,
            "write_key": self.kept / "baseline-key.json",
            "out": self.kept,
            "run_id": "123",
            "check_baseline": self.kept,
            "baseline_run": "123",
            "trimming": "off",
            "result_cache": "off",
        }
        values.update(over)
        return argparse.Namespace(**values)

    def keep(self, runs=None, kept_named=None, **results):
        # kept_named: the pull requests the kept run was asked to run (a run of named cases).
        chosen = [c for n in kept_named for c in self.cases if c["pr"] == n] if kept_named else self.cases
        runs = runs or [
            run_record(c["pr"], "without", 0.4, models=["claude-test-2026"])
            for c in chosen
        ]
        if kept_named:
            results.setdefault("named_cases", list(kept_named))
            results.setdefault("case_count", len(kept_named))
        truth = self.truth
        (self.kept / "logs").mkdir(exist_ok=True)
        for r in runs:
            r["files"] = truth.get(r["pr"], ["a"])[:1]
            r["f1"], r["recall"], r["precision"] = kb.score(
                r["files"], truth.get(r["pr"], [])
            )
            (self.kept / "logs" / f"pr-{r['pr']}--without.log").write_text(
                json.dumps({"files": r["files"]})
            )
        document = {
            "conditions": ["without"],
            "stopped": None,
            "case_count": len(chosen),
            "runs": runs,
            "model": "claude-test",
            "cases": [
                {"pr": c["pr"], "scored_files": self.truth[c["pr"]]} for c in chosen
            ],
            "cases_sha256": kb.file_sha256(self.cases_file),
            "base_commit": kb.read_cases(self.cases_file)["base_commit"],
            "timeout": 300,
            **results,
        }
        (self.kept / "results.json").write_text(json.dumps(document))
        kb.write_key(
            self.options(
                named_cases=" ".join(map(str, kept_named)) if kept_named else None,
                max_case_usd=getattr(self, "kept_cap", None),
            )
        )

    def test_a_kept_run_of_the_same_named_cases_is_reused(self):
        a, b, c = (x["pr"] for x in self.cases)
        self.keep(kept_named=[a, b])
        # The same set is accepted, in the order named or another.
        for named in (f"{a} {b}", f"{b},{a}"):
            self.assertIn("matches", kb.check_baseline(self.options(named_cases=named)))

    def test_a_kept_run_of_other_cases_than_the_named_ones_is_refused(self):
        a, b, c = (x["pr"] for x in self.cases)
        self.keep(kept_named=[a, b])
        for named, expected in (
            (f"{a}", f"only in the kept run: #{b}"),  # the kept run has one more
            (f"{a} {b} {c}", f"only in this run: #{c}"),  # the kept run has one fewer
            (f"{a} {c}", f"only in this run: #{c}"),  # one other
            (None, "holds 2 cases and this run 3"),  # no cases: a kept run of two is not all
        ):
            with self.assertRaises(kb.BacktestError, msg=str(named)) as caught:
                kb.check_baseline(self.options(named_cases=named))
            self.assertIn("did not run the same cases", str(caught.exception))
            self.assertIn(expected, str(caught.exception))

    def test_a_kept_run_of_every_case_is_refused_for_named_cases(self):
        a, b, c = (x["pr"] for x in self.cases)
        self.keep()
        with self.assertRaises(kb.BacktestError) as caught:
            kb.check_baseline(self.options(named_cases=f"{a} {b}"))
        self.assertIn(f"only in the kept run: #{c}", str(caught.exception))
        self.assertIn("holds 3 cases and this run 2", str(caught.exception))
        # Without cases the reuse is as before.
        self.assertIn("matches", kb.check_baseline(self.options()))

    def test_the_named_cases_must_be_the_kept_files_own_say(self):
        a, b, c = (x["pr"] for x in self.cases)
        # The key says two cases, the case records hold three (or the other way round).
        self.keep(named_cases=[a, b])
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options(named_cases=f"{a} {b}"))
        self.keep(kept_named=[a, b])
        saved = json.loads((self.kept / "baseline-key.json").read_text())
        saved["key"]["named_cases"] = [a, "x"]
        (self.kept / "baseline-key.json").write_text(json.dumps(saved))
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options(named_cases=f"{a} {b}"))

    def test_a_matching_complete_baseline_is_accepted(self):
        self.keep()
        saved = json.loads((self.kept / "baseline-key.json").read_text())
        self.assertEqual(saved["run_id"], "123")
        for field in (
            "model",
            "resolved_models",
            "cases_sha256",
            "prompt_sha256",
            "runtime_version",
            "runtime_sha256",
            "runtime_settings_sha256",
            "per_case_timeout",
            "harness_commit",
            "cutoff",
        ):
            self.assertIn(field, saved["key"])
        self.assertEqual(saved["key"]["resolved_models"], ["claude-test-2026"])
        self.assertIn("matches", kb.check_baseline(self.options()))

    def test_a_kept_run_with_other_switches_or_relay_is_refused(self):
        self.keep()
        saved = json.loads((self.kept / "baseline-key.json").read_text())["key"]
        for field in ("relay_sha256", "sandbox", "trimming", "result_cache"):
            self.assertIn(field, saved)
        for over in ({"trimming": "on", "result_cache": "on"},):
            with self.assertRaises(kb.BacktestError, msg=str(over)):
                kb.check_baseline(self.options(**over))
        with unittest.mock.patch.object(kb, "relay_hash", lambda: "0" * 64):
            with self.assertRaises(kb.BacktestError):
                kb.check_baseline(self.options())
        # A key from before these fields is not the same work.
        path = self.kept / "baseline-key.json"
        document = json.loads(path.read_text())
        del document["key"]["relay_sha256"]
        path.write_text(json.dumps(document))
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options())

    def test_any_differing_field_refuses_the_baseline(self):
        self.keep()
        for over in (
            {"model": "claude-other"},
            {"runtime_version": "2.0.28"},
            {"runtime_sha256": "s" * 64},
            {"timeout": 200},
        ):
            with self.assertRaises(kb.BacktestError, msg=str(over)):
                kb.check_baseline(self.options(**over))
        # A different cases file (another cutoff, rule or requirement text).
        self.cases_file.write_text(self.cases_file.read_text() + "\n")
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options())
        # A changed key file.
        saved = json.loads((self.kept / "baseline-key.json").read_text())
        saved["key"]["prompt_sha256"] = "0" * 64
        (self.kept / "baseline-key.json").write_text(json.dumps(saved))
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options())

    def test_a_diff_of_allowed_files_only_is_accepted(self):
        self.keep()
        self.commit_files(
            {
                "components/cli/knowledge_index.py": "x = 1\n",
                "docs/guide/a.md": "a\n",
                "docs/notes.txt": "a\n",
                "tests/unit/test_x.py": "x = 1\n",
                "README.md": "a\n",
                "sub/NOTES.md": "a\n",
                ".github/workflows/knowledge-backtest.yml": "a: 1\n",
            }
        )
        self.assertIn("matches", kb.check_baseline(self.options()))

    def test_a_changed_file_outside_the_allowed_set_is_refused(self):
        self.keep()
        for name in (
            "components/cli/coding.py",
            "components/control-plane/app.py",
            "components/cli/knowledge_x/deep.py",
            ".github/workflows/other.yml",
        ):
            self.commit_files({"docs/ok.md": name, name: name + "\n"})
            with self.assertRaises(kb.BacktestError, msg=name) as caught:
                kb.check_baseline(self.options())
            self.assertIn(name, str(caught.exception))
            self.assertIn("run without baseline_run", str(caught.exception))
            self.assertNotIn("docs/ok.md", str(caught.exception))

    def test_keeplane_py_may_only_gain_lines(self):
        self.keep()
        self.commit_files({"components/cli/keeplane.py": "a = 1\nb = 2\n"})
        self.git("update-ref", "refs/kept", "HEAD")
        kept = self.git("rev-parse", "HEAD")
        self.commit_files({"components/cli/keeplane.py": "a = 1\nb = 2\nc = 3\n"})
        options = self.options(kept_commit=kept)
        saved = json.loads((self.kept / "baseline-key.json").read_text())
        saved["key"]["harness_commit"] = kept
        (self.kept / "baseline-key.json").write_text(json.dumps(saved))
        self.assertIn("matches", kb.check_baseline(options))
        self.commit_files({"components/cli/keeplane.py": "a = 1\nc = 3\n"})
        with self.assertRaises(kb.BacktestError) as caught:
            kb.check_baseline(options)
        self.assertIn("components/cli/keeplane.py", str(caught.exception))

    def test_a_rename_is_a_delete_and_an_add(self):
        self.keep()
        (self.harness / "docs").mkdir()
        self.git("mv", "components/cli/coding.py", "docs/coding.md")
        self.git("commit", "-q", "-m", "move")
        with self.assertRaises(kb.BacktestError) as caught:
            kb.check_baseline(self.options())
        self.assertIn("components/cli/coding.py", str(caught.exception))

    def test_the_kept_commit_comes_from_the_run_and_must_match_the_key(self):
        self.keep()
        self.commit_files({"docs/a.md": "a\n"})
        later = self.git("rev-parse", "HEAD")
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options(kept_commit=later))
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options(kept_commit=None))

    def test_a_case_that_scores_prices_or_parses_differently_is_refused(self):
        self.keep()
        results = json.loads((self.kept / "results.json").read_text())
        original = json.dumps(results)
        log = self.kept / "logs" / f"pr-{self.cases[0]['pr']}--without.log"
        saved_log = log.read_text()
        for change in (
            lambda r: r["runs"][0].update(f1=0.99),
            lambda r: r["runs"][0].update(cost_usd="123"),
            lambda r: r["runs"][0].update(models=["unpriced"]),
            lambda r: r["runs"][0].update(output_tokens=None),
        ):
            changed = json.loads(original)
            change(changed)
            (self.kept / "results.json").write_text(json.dumps(changed))
            with self.assertRaises(kb.BacktestError):
                kb.check_baseline(self.options())
        (self.kept / "results.json").write_text(original)
        log.write_text('{"files": ["other/File.java"]}')
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options())
        log.unlink()
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options())
        log.write_text(saved_log)
        self.assertIn("matches", kb.check_baseline(self.options()))

    def test_a_malformed_stored_cost_or_token_count_is_refused_cleanly(self):
        self.keep()
        original = (self.kept / "results.json").read_text()
        for field, value in (
            ("cost_usd", "not a number"),
            ("cost_usd", ["1"]),
            ("cost_usd", "NaN"),
            ("input_tokens", "12"),
            ("output_tokens", 1.5),
            ("cache_read_tokens", True),
        ):
            changed = json.loads(original)
            changed["runs"][0][field] = value
            (self.kept / "results.json").write_text(json.dumps(changed))
            with self.assertRaises(kb.BacktestError, msg=f"{field}={value!r}"):
                kb.check_baseline(self.options())

    def test_a_kept_case_with_no_readable_answer_is_reused_as_stored(self):
        # DolphinScheduler #18827 in the kept run finished (exit 0, 183 seconds) with
        # no answer the parser could read: no files, F1 0, and real tokens and cost.
        self.keep()
        results = json.loads((self.kept / "results.json").read_text())
        record = results["runs"][0]
        record.update(files=[], parsed=False, f1=0.0, recall=0.0, precision=0.0)
        (self.kept / "results.json").write_text(json.dumps(results))
        (self.kept / "logs" / f"pr-{record['pr']}--without.log").write_text(
            "I looked at the code.\nAnswered by claude-test.\n"
        )
        self.assertIn("matches", kb.check_baseline(self.options()))

    def test_a_kept_run_with_a_timed_out_case_is_still_refused(self):
        # Its stored cost would be a charge, not a measured cost: never reused.
        cases = self.cases
        runs = [
            run_record(c["pr"], "without", 0.4, models=["claude-test-2026"])
            for c in cases
        ]
        runs[0].update(
            exit_status=124, timed_out=True, charged=True, cost_note="charged"
        )
        self.keep(runs=runs)
        with self.assertRaises(kb.BacktestError) as caught:
            kb.check_baseline(self.options())
        self.assertIn("failed or timed-out", str(caught.exception))

    def test_a_kept_commit_that_is_not_an_ancestor_is_refused(self):
        self.keep()
        self.git("checkout", "-q", "-b", "side")
        self.commit_files({"docs/side.md": "a\n"})
        side = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", self.first)
        self.commit_files({"docs/main.md": "a\n"})
        saved = json.loads((self.kept / "baseline-key.json").read_text())
        saved["key"]["harness_commit"] = side
        (self.kept / "baseline-key.json").write_text(json.dumps(saved))
        with self.assertRaises(kb.BacktestError) as caught:
            kb.check_baseline(self.options(kept_commit=side))
        self.assertIn("not an ancestor", str(caught.exception))

    def test_the_knowledge_base_finder_finds_nothing_in_a_case_folder(self):
        from components.cli import knowledge_access

        (self.root / "other").mkdir()
        repo, _ = make_history(self.root / "other")
        parent = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        work = self.root / "case"
        kb.make_case_folder(repo, parent, work)
        self.assertIsNone(knowledge_access.find(work))

    def test_the_refusal_names_only_the_first_few_paths(self):
        self.keep()
        self.commit_files({f"components/x/f{i}.py": "x\n" for i in range(8)})
        with self.assertRaises(kb.BacktestError) as caught:
            kb.check_baseline(self.options())
        self.assertIn("and 3 more", str(caught.exception))

    def test_an_unknown_kept_commit_is_refused(self):
        self.keep()
        saved = json.loads((self.kept / "baseline-key.json").read_text())
        for commit in ("f" * 40, None, "--output=x", "HEAD"):
            saved["key"]["harness_commit"] = commit
            (self.kept / "baseline-key.json").write_text(json.dumps(saved))
            with self.assertRaises(kb.BacktestError, msg=str(commit)):
                kb.check_baseline(self.options())

    def test_a_key_of_the_current_format_is_read_for_its_commit(self):
        self.keep()
        saved = json.loads((self.kept / "baseline-key.json").read_text())
        self.assertEqual(saved["key"]["format"], 2)
        self.assertEqual(saved["key"]["harness_commit"], self.first)
        self.commit_files({"docs/a.md": "a\n"})
        # This run's own commit no longer has to be the kept one.
        self.assertIn(
            "matches", kb.check_baseline(self.options(harness_commit="e" * 40))
        )

    def test_an_incomplete_baseline_is_refused(self):
        full = [run_record(c["pr"], "without", 0.4, models=["m"]) for c in self.cases]
        for runs, extra in (
            (full[:2], {}),  # a case missing
            (
                [
                    *full[:2],
                    run_record(
                        full[2]["pr"],
                        "without",
                        0.4,
                        exit_status="timeout",
                        models=["m"],
                    ),
                ],
                {},
            ),
            (
                [
                    *full[:2],
                    run_record(
                        full[2]["pr"], "without", 0.4, tokens=None, models=["m"]
                    ),
                ],
                {},
            ),
            (full, {"stopped": "Stopped before PR #3"}),
            (full, {"conditions": ["with", "without"]}),
        ):
            self.keep(runs, **extra)
            with self.assertRaises(kb.BacktestError):
                kb.check_baseline(self.options())

    def capped_runs(self, last, cap="0.2"):
        runs = [
            run_record(c["pr"], "without", 0.4, models=["claude-test-2026"])
            for c in self.cases
        ]
        runs[-1] = run_record(
            self.cases[-1]["pr"], "without", 0.0, exit_status=last,
            models=["claude-test-2026"], cost_cap=cap, capped=last == 125,
        )
        return runs

    def test_a_kept_run_with_a_case_stopped_at_the_same_cap_is_reused(self):
        self.kept_cap = "0.2"
        self.keep(self.capped_runs(125))
        for spelling in ("0.2", "0.20"):
            said = kb.check_baseline(self.options(max_case_usd=spelling))
            self.assertIn("matches", said)
            self.assertIn("The kept run has 1 case(s) stopped at the cost cap.", said)
        self.kept_cap = None
        self.keep()  # no capped case: nothing is said about the cap
        self.assertNotIn("stopped at the cost cap", kb.check_baseline(self.options()))

    def test_a_kept_run_with_a_capped_case_is_refused_for_another_cap_or_none(self):
        self.kept_cap = "0.2"
        self.keep(self.capped_runs(125))
        for over in ({"max_case_usd": "0.3"}, {"max_case_usd": None}):
            with self.assertRaises(kb.BacktestError, msg=str(over)):
                kb.check_baseline(self.options(**over))
        # Even a key that agrees cannot excuse a case capped at another cap.
        self.keep(self.capped_runs(125, cap="0.1"))
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options(max_case_usd="0.2"))

    def test_a_kept_run_with_a_failed_or_timed_out_case_is_refused_under_a_cap(self):
        self.kept_cap = "0.2"
        for status in (1, "timeout", 124):
            self.keep(self.capped_runs(status))
            with self.assertRaises(kb.BacktestError, msg=str(status)) as caught:
                kb.check_baseline(self.options(max_case_usd="0.2"))
            self.assertIn("failed or timed-out", str(caught.exception))

    def test_a_kept_run_of_a_connection_model_is_priced_only_by_the_list_it_is_given(self):
        # The connection's own rates are in a one-row list the job writes; the shipped
        # list has no row for the model.
        own = self.root / "connection-prices.json"
        own.write_text(
            (self.root / "prices.json").read_text().replace("claude-test-2026", "conn-model")
        )
        runs = [run_record(c["pr"], "without", 0.4, models=["conn-model"]) for c in self.cases]
        self.keep(runs)
        self.assertIn("matches", kb.check_baseline(self.options(price_list=str(own))))
        with self.assertRaises(kb.BacktestError) as caught:
            kb.check_baseline(self.options(price_list=str(kb.PRICE_LIST)))
        self.assertIn("cannot be priced again", str(caught.exception))

    def test_a_capped_case_needs_the_recorded_mark_and_a_cap_that_is_a_number(self):
        self.kept_cap = "0.2"
        for bad in ("abc", ["0.2"], {"a": 1}, True, "NaN", "", "1e999999999"):
            self.keep(self.capped_runs(125, cap=bad))
            with self.assertRaises(kb.BacktestError, msg=repr(bad)):
                kb.check_baseline(self.options(max_case_usd="0.2"))
        # Exit 125 and a cap without the recorded capped mark is a failed case.
        runs = self.capped_runs(125)
        runs[-1].pop("capped")
        self.keep(runs)
        with self.assertRaises(kb.BacktestError) as caught:
            kb.check_baseline(self.options(max_case_usd="0.2"))
        self.assertIn("failed or timed-out", str(caught.exception))

    def test_the_kept_run_must_be_the_named_run_and_the_same_work(self):
        self.keep()
        with self.assertRaises(kb.BacktestError):  # another run's key
            kb.check_baseline(self.options(baseline_run="124"))
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options(baseline_run=None))
        for field, value in (
            ("model", "claude-other"),
            ("cases_sha256", "0" * 64),
            ("base_commit", "f" * 40),
            ("timeout", 60),
        ):
            self.keep(**{field: value})
            with self.assertRaises(kb.BacktestError, msg=field):
                kb.check_baseline(self.options())

    def test_the_timeout_in_the_key_is_the_one_the_run_used(self):
        self.keep(timeout=120)
        saved = json.loads((self.kept / "baseline-key.json").read_text())
        self.assertEqual(saved["key"]["per_case_timeout"], 120)
        with self.assertRaises(kb.BacktestError):  # this run would use 300
            kb.check_baseline(self.options())

    def test_a_missing_key_or_results_is_refused(self):
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options())

    def test_the_prompt_hash_changes_with_the_prompt(self):
        a = kb.prompt_hash()
        other = kb.Rule(("a",), ("x/",), (), (), ())
        self.assertNotEqual(a, kb.prompt_hash(other))

    def test_earlier_paid_runs_on_the_same_cases_are_listed(self):
        self.keep()
        sha = kb.file_sha256(self.cases_file)
        keys = []
        for run_id, cases_sha in (("5", sha), ("9", sha), ("7", "other"), ("123", sha)):
            path = self.root / f"k{run_id}.json"
            path.write_text(
                json.dumps({"key": {"cases_sha256": cases_sha}, "run_id": run_id})
            )
            keys.append(path)
        odd = self.root / "odd.json"
        odd.write_text(json.dumps({"key": {"cases_sha256": sha}, "run_id": "abc"}))
        keys += [odd, self.root / "missing.json"]
        self.assertEqual(kb.earlier_runs(keys, sha, "123"), ["5", "9"])


class ReportTests(unittest.TestCase):
    def document(self, condition, f1s, tokens=1000, **extra):
        runs = cohort(condition, f1s, tokens)
        for run in runs:
            run["questions"] = {
                "kb_uses": {"calls": 2, "chars": 400},
                "kb_touches": {"calls": 1, "chars": 41},
            }
            run["knowledge_calls"] = 3 if condition == "with" else 0
        return {
            "model": "m",
            "base_commit": "b" * 40,
            "cutoff_commit": "c" * 40,
            "cases_sha256": "a" * 64,
            "timeout": 300,
            "price_list_date": "2026-11-09",
            "rates": {"new": "1", "write": "1.25", "read": "0.1", "output": "5"},
            "conditions": [condition],
            "case_count": len(f1s),
            "stopped": None,
            "runs": runs,
            "cases": [
                {"pr": pr, "scored_files": ["x", "y"], "requirement": f"Fix thing {pr}"}
                for pr in range(len(f1s))
            ],
            **extra,
        }

    def test_the_report_has_totals_a_per_case_table_n_and_the_pass_mark(self):
        text = kb.build_report(
            [
                self.document("with", [0.5, 1.0], 500),
                self.document("without", [0.0, 0.5], 1500),
            ]
        )
        self.assertIn("n = 2, single run", text)
        self.assertIn(
            "| With knowledge base | 2 | 0.750 | 0.750 | 0.750 | 1,000 | 20 | $1.0000 |",
            text,
        )
        self.assertIn(
            "| Without | 2 | 0.250 | 0.250 | 0.250 | 3,000 | 20 | $3.0000 |", text
        )
        self.assertIn("## Per case", text)
        self.assertIn("Pass: the knowledge base cost 66.7% less", text)
        self.assertIn(
            "A difference this small over 2 cases from one run is not proof.", text
        )

    def test_the_report_shows_the_three_kinds_apart_with_the_rate_of_each(self):
        with_ = self.document("with", [0.5, 1.0], 500)
        for run in with_["runs"]:
            run.update(
                input_tokens=1000,
                new_tokens=300,
                cache_write_tokens=200,
                cache_read_tokens=500,
                cost_usd="0.123",
                cost_parts={
                    "new": "0.03",
                    "write": "0.05",
                    "read": "0.04",
                    "output": "0",
                },
            )
        text = kb.build_report([with_, self.document("without", [0.0, 0.5], 1500)])
        self.assertIn("## Cost by kind", text)
        self.assertIn("| Kind | Rate per million | With knowledge base: tokens", text)
        self.assertIn("| New input | $1 | 600 | $0.0600 | 3,000 | $3.0000 |", text)
        self.assertIn("| Cache write | $1.25 | 400 | $0.1000 | 0 | $0.0000 |", text)
        self.assertIn("| Cache read | $0.1 | 1,000 | $0.0800 | 0 | $0.0000 |", text)
        self.assertIn("| Output | $5 |", text)
        # And per case.
        self.assertIn("| New input | Cache write | Cache read |", text)
        self.assertIn("| 300 | 200 | 500 |", text)

    def test_the_totals_add_up_only_the_cases_that_ran_in_both_conditions(self):
        # The old bug: 7 cases with the knowledge base and 4 without, with the
        # tokens and cost added over all runs but the scores over the pairs.
        with_ = self.document("with", [0.5] * 7, 1000)
        without = self.document("without", [0.25] * 4, 3000)
        with_["case_count"] = without["case_count"] = 7
        text = kb.build_report([with_, without])
        self.assertIn("n = 4, single run", text)
        self.assertIn(
            "| With knowledge base | 4 | 0.500 | 0.500 | 0.500 | 4,000 | 40 | $4.0000 |",
            text,
        )
        self.assertIn(
            "| Without | 4 | 0.250 | 0.250 | 0.250 | 12,000 | 40 | $12.0000 |", text
        )
        self.assertNotIn("7,000", text)
        self.assertNotIn("$7.0000", text)
        # The three others are listed apart, with no totals.
        self.assertIn("## Cases that did not run in both conditions", text)
        self.assertIn("| #6 | with | 0.50 | $1.0000 |", text)
        self.assertIn("| #4 | with | 0.50 | $1.0000 |", text)
        self.assertNotIn(
            "| #3 | with | 0.50 | $1.0000 |", text.split("## Cases that")[1]
        )
        self.assertIn("Only 4 of 7 cases ran under both conditions", text)
        self.assertNotIn("Pass:", text)

    def test_the_pass_mark_uses_the_paired_cases_for_cost_and_score(self):
        # Three paired cases (cost 1 vs 2 each) and two unpaired with-cases that
        # cost a lot: the paired cost alone decides.
        with_ = self.document("with", [0.5] * 5, 1000)
        for run in with_["runs"][3:]:
            run.update(tokens=0)
            run.update(cost_usd="100", new_tokens=100, input_tokens=100)
        without = self.document("without", [0.5] * 3, 2000)
        with_["case_count"] = without["case_count"] = 3
        text = kb.build_report([with_, without])
        self.assertIn("Pass: the knowledge base cost 50.0% less", text)

    def test_a_failing_pass_mark_is_reported(self):
        text = kb.build_report(
            [self.document("with", [0.2], 1500), self.document("without", [0.4], 1000)]
        )
        self.assertIn("Fail: ", text)
        self.assertNotIn("Pass:", text)

    def test_one_condition_alone_has_no_verdict(self):
        text = kb.build_report([self.document("with", [1.0])])
        self.assertIn("Only one condition was run", text)

    def test_a_half_that_wrote_no_results_is_named_in_the_first_lines(self):
        for missing, ran in (("with", "without"), ("without", "with")):
            text = kb.build_report([self.document(ran, [1.0])], unfinished=(missing,))
            head = text.splitlines()[:5]
            self.assertIn(
                f"The {missing}-knowledge half did not finish: no results were "
                "written. See its job log.",
                head,
            )
            self.assertNotIn("Only one condition was run", text)
        # Nothing asked for and missing: the old sentence stays.
        self.assertIn(
            "Only one condition was run", kb.build_report([self.document("with", [1.0])])
        )

    def test_the_build_usage_still_shows_when_the_with_half_did_not_finish(self):
        document = self.document("without", [1.0])
        document["build"] = {"input_tokens": 10, "output_tokens": 5, "cost_usd": "0.25"}
        text = kb.build_report([document], unfinished=("with",))
        self.assertIn("## Knowledge base build", text)
        self.assertIn("$0.2500", text)
        self.assertIn("The with-knowledge half did not finish", text)

    def test_the_unfinished_option_reads_the_conditions(self):
        parser = argparse.ArgumentParser()
        kb.add_arguments(parser)
        options = parser.parse_args(["--report", "a.json", "--unfinished", "with"])
        self.assertEqual(options.unfinished, ["with"])
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            parser.parse_args(["--report", "a.json", "--unfinished", "neither"])

    def test_two_model_ids_give_no_verdict(self):
        other = self.document("without", [0.4])
        other["runs"][0]["models"] = ["another-id"]
        text = kb.build_report([self.document("with", [0.5]), other])
        self.assertIn("different model IDs, so there is no verdict", text)
        self.assertNotIn("Pass:", text)

    def test_results_for_other_models_cases_or_limits_cannot_be_combined(self):
        for field, value in (("model", "n"), ("cases_sha256", "z"), ("timeout", 60)):
            other = dict(self.document("without", [0.0]), **{field: value})
            with self.assertRaises(kb.BacktestError, msg=field):
                kb.build_report([self.document("with", [0.0]), other])

    def test_a_missing_cost_is_shown_not_counted_as_zero(self):
        document = self.document("with", [1.0, 1.0])
        document["runs"][1].update(cost_usd=None, cost_note="no tokens recorded")
        text = kb.build_report([document, self.document("without", [0.0, 0.0])])
        self.assertIn("$1.0000+", text)
        self.assertIn("no tokens recorded", text)

    def test_the_report_has_a_questions_table_with_estimated_tokens(self):
        text = kb.build_report(
            [
                self.document("with", [0.5, 0.5], 500),
                self.document("without", [0.5, 0.5]),
            ]
        )
        self.assertIn("## Questions used", text)
        self.assertIn("answer characters divided by 4", text)
        self.assertIn("| kb_uses | 4 | 800 | 200 |", text)
        self.assertIn("| kb_touches | 2 | 82 | 20 |", text)
        self.assertIn("| kb_entry_points | 0 | 0 | 0 |", text)
        self.assertIn("| All | 6 | 882 | 220 |", text)

    def test_the_report_names_the_baseline_run_and_earlier_paid_runs(self):
        text = kb.build_report(
            [self.document("with", [0.5]), self.document("without", [0.5])],
            baseline_run="777",
            earlier_runs=["5", "9"],
        )
        self.assertIn("kept result of workflow run 777", text)
        self.assertIn("Earlier paid runs on these same cases", text)
        self.assertIn("5, 9", text)
        self.assertIn("AGENTS.md and CLAUDE.md", text)
        self.assertIn("both conditions alike", text)

    def test_the_report_lists_the_requirements(self):
        text = kb.build_report([self.document("with", [0.5, 0.5])])
        self.assertIn("## Requirements", text)
        self.assertIn("\n    Fix thing 1\n", text)

    def test_a_requirement_is_printed_inert(self):
        document = self.document("with", [0.5])
        document["cases"][0]["requirement"] = (
            "::error::stop <script>alert(1)</script> & @owner @team/x " + "word " * 60
        )
        text = kb.build_report([document])
        section = text.split("Pull request #0:", 1)[1].split("Scores compare", 1)[0]
        block = [line for line in section.splitlines() if line.strip()]
        self.assertTrue(block)
        for line in block:
            self.assertTrue(line.startswith("    "), line)  # an indented code block
        shown = "\n".join(block)
        self.assertIn(
            "::error::stop &lt;script&gt;alert(1)&lt;/script&gt; &amp;", shown
        )
        self.assertNotIn("<script>", text)
        self.assertNotIn("@o", shown)  # every @ is followed by a zero-width space
        self.assertIn("@\u200bowner @\u200bteam/x", shown)
        self.assertGreater(len(block), 1)  # long text wraps, every line indented

    def test_every_printed_line_of_a_report_starts_with_spaces(self):
        text = kb.indented("# Title\n::error::x\n\n| a |")
        for line in text.splitlines():
            self.assertTrue(line.startswith("  "), line)
        done = subprocess.run(
            [sys.executable, str(ROOT / "components/cli/knowledge_backtest.py")]
            + ["--report"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 2)  # no files: an error, not a report

    def test_the_report_command_prints_the_report_indented(self):
        with TemporaryDirectory() as tmp:
            document = self.document("with", [0.5])
            document["cases"][0]["requirement"] = "::warning::x"
            (Path(tmp) / "a.json").write_text(json.dumps(document))
            done = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "components/cli/knowledge_backtest.py"),
                    "--report",
                    f"{tmp}/a.json",
                    "--out",
                    f"{tmp}/out",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            lines = [line for line in done.stdout.splitlines() if line]
            self.assertTrue(lines)
            self.assertTrue(all(line.startswith("  ") for line in lines))
            self.assertFalse(
                any(line.startswith("::") for line in done.stdout.splitlines())
            )

    def test_keeplane_knowledge_backtest_prints_the_report_indented(self):
        with TemporaryDirectory() as tmp:
            document = self.document("with", [0.5])
            document["cases"][0]["requirement"] = "::warning::x"
            (Path(tmp) / "a.json").write_text(json.dumps(document))
            done = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "components/cli/keeplane.py"),
                    "knowledge",
                    "backtest",
                    "--report",
                    f"{tmp}/a.json",
                    "--out",
                    f"{tmp}/out",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            lines = [line for line in done.stdout.splitlines() if line]
            self.assertTrue(lines)
            self.assertTrue(all(line.startswith("  ") for line in lines))
            self.assertFalse(
                any(line.startswith("::") for line in done.stdout.splitlines())
            )

    def test_report_mode_writes_results_and_report_files(self):
        with TemporaryDirectory() as tmp:
            for name, condition in (("a", "with"), ("b", "without")):
                (Path(tmp) / f"{name}.json").write_text(
                    json.dumps(
                        self.document(condition, [0.5], 500 if name == "a" else 900)
                    )
                )
            out = Path(tmp) / "out"
            options = kb.add_arguments(argparse.ArgumentParser()).parse_args(
                [
                    "--report",
                    f"{tmp}/a.json",
                    f"{tmp}/b.json",
                    "--out",
                    str(out),
                    "--baseline-run",
                    "42",
                ]
            )
            self.assertIn("n = 1, single run", kb.run(options))
            self.assertIn("workflow run 42", (out / "report.md").read_text())
            combined = json.loads((out / "results.json").read_text())
            self.assertEqual(combined["conditions"], ["with", "without"])

    def test_the_report_shows_the_build_tokens_and_cost(self):
        document = self.document("with", [1.0])
        document["build"] = {
            "input_tokens": 5000,
            "output_tokens": 700,
            "cost_usd": "0.25",
        }
        text = kb.build_report([document])
        self.assertIn("## Knowledge base build", text)
        self.assertIn("5,000 input, 700 output, Estimate $0.2500, Confirmed not confirmed", text)
        self.assertIn("not part of the totals or the pass mark", text)

    def test_the_report_says_when_the_overview_came_from_the_index(self):
        document = self.document("with", [1.0])
        document["build"] = {"input_tokens": 5000, "output_tokens": 700, "cost_usd": "0.25"}
        self.assertNotIn("put together from the index", kb.build_report([document]))
        document["build"]["overview_from_index"] = True
        self.assertIn(
            "The overview was put together from the index: the model gave no text for it.",
            kb.build_report([document]),
        )

    def test_the_mark_is_read_from_the_knowledge_base_beside_the_usage_files(self):
        with TemporaryDirectory() as tmp:
            after = Path(tmp) / "build-usage-after.json"
            self.assertFalse(kb.overview_from_index(after))
            (Path(tmp) / "knowledge").mkdir()
            index = Path(tmp) / "knowledge" / "index.json"
            index.write_text('{"overview_source": "index"}')
            self.assertTrue(kb.overview_from_index(after))
            for text in ('{"overview_source": "model"}', "{}", "not json", "[]"):
                index.write_text(text)
                self.assertFalse(kb.overview_from_index(after))

    def test_the_mark_is_not_read_through_a_link_or_from_a_huge_file(self):
        with TemporaryDirectory() as tmp:
            after = Path(tmp) / "build-usage-after.json"
            outside = Path(tmp) / "outside.json"
            outside.write_text('{"overview_source": "index"}')
            folder = Path(tmp) / "knowledge"
            folder.mkdir()
            (folder / "index.json").symlink_to(outside)
            self.assertFalse(kb.overview_from_index(after))
            (folder / "index.json").unlink()
            (folder / "index.json").write_text(
                '{"overview_source": "index", "pad": "' + "x" * kb.INDEX_MARK_LIMIT + '"}'
            )
            self.assertFalse(kb.overview_from_index(after))
        with TemporaryDirectory() as tmp:
            real = Path(tmp) / "real"
            (real).mkdir()
            (real / "index.json").write_text('{"overview_source": "index"}')
            (Path(tmp) / "knowledge").symlink_to(real)
            self.assertFalse(kb.overview_from_index(Path(tmp) / "after.json"))

    def test_the_report_command_sets_the_line_from_the_build_folder(self):
        for marked in (True, False):
            with TemporaryDirectory() as tmp:
                BudgetTests().prices(tmp, "1", "1", write="1", read="1")
                before = Path(tmp) / "build-usage-before.json"
                after = Path(tmp) / "build-usage-after.json"
                before.write_text(json.dumps({"claude-test": [100, 10, 100, 0, 0, 0]}))
                after.write_text(json.dumps({"claude-test": [1100, 210, 1100, 0, 0, 0]}))
                (Path(tmp) / "knowledge").mkdir()
                (Path(tmp) / "knowledge" / "index.json").write_text(
                    '{"overview_source": "%s"}' % ("index" if marked else "model")
                )
                (Path(tmp) / "r.json").write_text(
                    json.dumps(self.document("with", [1.0]))
                )
                out = Path(tmp) / "out"
                options = kb.add_arguments(argparse.ArgumentParser()).parse_args(
                    [
                        "--report", f"{tmp}/r.json", "--out", str(out),
                        "--build-usage", str(before), str(after),
                        "--price-list", f"{tmp}/p.json",
                    ]
                )
                kb.run(options)
                text = (out / "report.md").read_text()
                line = "The overview was put together from the index"
                self.assertEqual(line in text, marked)
                self.assertEqual(
                    json.loads((out / "results.json").read_text())["build"].get(
                        "overview_from_index"
                    ),
                    True if marked else None,
                )

    def test_the_build_usage_is_the_change_between_two_snapshots(self):
        with TemporaryDirectory() as tmp:
            before, after = Path(tmp) / "b.json", Path(tmp) / "a.json"
            before.write_text(json.dumps({"claude-test": [100, 10, 100, 0, 0, 0]}))
            after.write_text(json.dumps({"claude-test": [1100, 210, 1100, 0, 0, 0]}))
            prices = BudgetTests().prices(tmp, "1000", "1000")
            build = kb.build_usage(before, after, prices)
            self.assertEqual(
                (build["input_tokens"], build["output_tokens"]), (1000, 200)
            )
            self.assertEqual(Decimal(build["cost_usd"]), Decimal("1.2"))


class BuildTotalsTests(unittest.TestCase):
    """KBT-46: the build's totals go through a JSON file with the provider's charge intact."""

    def snapshot(self, folder, name, rows):
        path = Path(folder) / name
        options = argparse.Namespace(
            keeplane="keeplane",
            sandbox_users=False,
            keep_privileges=True,
            profile=None,
            developer_home=None,
            usage_snapshot=str(path),
        )
        with unittest.mock.patch.object(
            kb, "run_process", return_value=(0, usage_answer(rows), False)
        ), unittest.mock.patch.object(kb, "cli_environment", return_value={}):
            kb.run_snapshot(options)
        return path

    def test_a_snapshot_with_the_providers_charge_is_written_and_read_back(self):
        with TemporaryDirectory() as tmp:
            before = self.snapshot(tmp, "b.json", [("claude-test", month(100, 10))])
            # Three requests: one charged, one charged and one with no usage (estimated).
            period = month(
                2100,
                410,
                requests=4,
                requests_without_usage=1,
                provider_charge_usd="0.8000",
                provider_charge_requests=2,
            )
            after = self.snapshot(tmp, "a.json", [("claude-test", period)])
            written = json.loads(after.read_text())["claude-test"]
            self.assertIn("0.8000", written)  # a dollar text, not a Decimal
            prices = BudgetTests().prices(tmp, "1000", "1000")
            build = kb.build_usage(before, after, prices)
            self.assertEqual((build["input_tokens"], build["output_tokens"]), (2000, 400))
            # 3 requests in the build, one with no count: 2000 in and 400 out at $1000 a
            # million is $2.40 over the 2 counted, so the dearest figure is $1.20 and the
            # request with no count is priced at it.
            self.assertEqual(Decimal(build["cost_usd"]), Decimal("3.6"))
            self.assertEqual(build["estimated_requests"], 1)
            # The provider's charge is a floor: 2 of the 3 requests carried one.
            self.assertEqual(Decimal(build["provider_charge_floor_usd"]), Decimal("0.8"))
            self.assertEqual(build["provider_charge_requests"], 2)
            self.assertIsNone(build["provider_charge_usd"])
            self.assertEqual(build["counted_requests"], 3)
            document = ReportTests().document("with", [1.0])
            document["build"] = build
            text = kb.build_report([document])
            self.assertIn("Estimate $3.6000", text)
            self.assertIn("Confirmed $0.8000 (2 of 3 requests)", text)
            self.assertIn("1 request(s) with no count estimated", text)
            json.dumps(build)  # plain JSON types all through

    def test_the_reserve_counts_the_larger_figure(self):
        with TemporaryDirectory() as tmp:
            BudgetTests().prices(tmp, "1000", "1000", write="1000", read="1000")
            before = self.snapshot(tmp, "b.json", [("claude-test", month(100, 10))])
            period = month(1100, 210, provider_charge_usd="5.0", provider_charge_requests=1)
            after = self.snapshot(tmp, "a.json", [("claude-test", period)])
            options = argparse.Namespace(
                build_usage=(before, after),
                price_list=str(Path(tmp) / "p.json"),
                reserve=Decimal(2),
            )
            # Keeplane's figure is $1.20 and inside the reserve; the provider's is not.
            with self.assertRaises(kb.BacktestError):
                kb.check_build_cost(options)
            options.reserve = Decimal(6)
            self.assertIn("$5.0000", kb.check_build_cost(options))


class SnapshotReadingTests(unittest.TestCase):
    """KBT-47: a snapshot file is read strictly, and a charge that went down is no reading."""

    def test_a_row_with_a_value_that_is_not_a_count_is_refused(self):
        hostile = [
            [300, "10", 100, 0, 0, 0],  # a token count as text
            [300, None, 100, 0, 0, 0],  # a token count that is null
            [300, 10, 100, 0, 0, 0, 0, 1, "0.1", "x"],  # charged as text
            [300, 10, 100, 0, 0, 0, None, 1],  # unmetered null
            [300, 10, 100, 0, 0, 0, 0, 1, "-1", 0],  # a negative charge
            [300, 10, 100, 0, 0, 0, 0, 1, "abc", 0],  # a charge that is no number
            [300, 10, -5, 0, 0, 0],  # a negative kind
            [300, 10, True, 0, 0, 0],  # a boolean
            "300",
            [300, 10],
        ]
        for row in hostile:
            with self.subTest(row=row), self.assertRaises(kb.BacktestError):
                kb.read_snapshot_row(row)
        with TemporaryDirectory() as tmp:
            before, after = Path(tmp) / "b.json", Path(tmp) / "a.json"
            before.write_text(json.dumps({"m": [1, 1, 1, 0, 0, 0]}))
            after.write_text(json.dumps({"m": [300, "10", 100, 0, 0, 0]}))
            with self.assertRaises(kb.BacktestError):
                kb.build_usage(before, after, None)

    def test_the_kinds_and_an_older_snapshot_are_still_read(self):
        found = kb.read_snapshot_row([300, 10, None, None, None, None])
        self.assertEqual((found.new, found.charge, found.charged), (None, None, 0))
        found = kb.read_snapshot_row([300, 10, 100, 0, 0, 0, 0, 2, "0.25", 1])
        self.assertEqual((found.charge, found.charged), (Decimal("0.25"), 1))

    def test_a_charge_that_went_down_leaves_no_provider_figure(self):
        old = kb.Usage(100, 10, 100, 0, 0, 0, 0, 1, Decimal("0.0900"), 1)
        now = kb.Usage(200, 20, 200, 0, 0, 0, 0, 2, Decimal("0.0810"), 2)
        self.assertEqual(kb.charge_change(old, now, True), {})
        delta = kb.usage_delta({"m": old}, {"m": now})
        self.assertIsNone(delta["m"].charge)
        fields = kb.charge_fields(delta)
        self.assertIsNone(fields["provider_charge_floor_usd"])
        self.assertIsNone(fields["provider_charge_usd"])


class SwitchTests(unittest.TestCase):
    def rehearse(self, **kw):
        r = Rehearsal(self, {"with": [], "without": []}, **kw)
        r.options.condition = "without"
        return r

    def test_with_both_switches_off_nothing_changes_but_trimming_is_told_to_stop(self):
        r = self.rehearse()
        seen = []
        real = kb.run_process

        def spy(command, cwd, env, timeout, drop=False):
            if "code" in command and "--timeout" in command:
                seen.append((command, env))
            return real(command, cwd, env, timeout, drop)

        with unittest.mock.patch.object(kb, "run_process", spy):
            r.run()
        self.assertGreaterEqual(len(seen), 3)
        for command, env in seen:
            self.assertIn("--no-trim", command)
            self.assertNotIn("--trim", command)
            self.assertFalse("KEEPLANE_RESULT_CACHE" in env)
        self.assertEqual(r.results["trimming"], "off")
        self.assertEqual(r.results["result_cache"], "off")
        self.assertTrue(all("tool_stats" not in x for x in r.results["runs"]))

    def test_with_both_on_each_case_gets_a_cache_and_the_counts_are_kept_as_totals(self):
        r = self.rehearse(trimming="on", result_cache="on")
        seen = []
        real = kb.run_process

        def spy(command, cwd, env, timeout, drop=False):
            if "code" in command and "--timeout" in command:
                seen.append((command, env))
                folder = Path(env["KEEPLANE_RESULT_CACHE"])
                result_cache_module_stats = folder / "turn-stats.jsonl"
                result_cache_module_stats.write_text(
                    '{"event": "recall", "tool": "keeplane_recall"}\n'
                    '{"event": "hit", "tool": "keeplane_read"}\n'
                    '{"event": "miss", "tool": "keeplane_search"}\n'
                )
            return real(command, cwd, env, timeout, drop)

        with unittest.mock.patch.object(kb, "run_process", spy):
            r.run()
        for command, _ in seen:
            self.assertIn("--trim", command)
            self.assertNotIn("--no-trim", command)
        for record in r.results["runs"]:
            self.assertEqual(
                record["tool_stats"], {"recalls": 1, "cache_hits": 1, "cache_misses": 1}
            )
        self.assertEqual((r.results["trimming"], r.results["result_cache"]), ("on", "on"))

    def test_the_counts_a_model_could_forge_are_kept_as_whole_numbers_only(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "results"
            folder.mkdir()
            (folder / "turn-stats.jsonl").write_text(
                '{"event": "hit", "tool": "\\u0040evil\\n::error::x"}\n'
                "not json\n"
                '{"event": "recall", "tool": 5}\n'
                '{"event": "recall", "tool": "t"}\n'
            )
            stats = kb.tool_stats_of(folder)
            self.assertEqual(stats, {"recalls": 1, "cache_hits": 1, "cache_misses": 0})
            self.assertTrue(all(isinstance(v, int) for v in stats.values()))
            link = Path(tmp) / "link"
            link.symlink_to(folder)
            self.assertEqual(
                kb.tool_stats_of(link), {"recalls": 0, "cache_hits": 0, "cache_misses": 0}
            )
            self.assertEqual(
                kb.tool_stats_of(Path(tmp) / "none"),
                {"recalls": 0, "cache_hits": 0, "cache_misses": 0},
            )

    def test_a_pipe_in_place_of_the_stats_file_does_not_hang_the_run(self):
        from components.cli import result_cache

        zero = {"recalls": 0, "cache_hits": 0, "cache_misses": 0}
        with TemporaryDirectory() as tmp:
            os.mkfifo(Path(tmp) / "turn-stats.jsonl")
            self.assertEqual(kb.tool_stats_of(tmp), zero)
            # The cache's own reader refuses it too (it opens without blocking).
            self.assertEqual(
                result_cache.read_stats(tmp),
                {"recalls": 0, "cache_hits": {}, "cache_misses": {}},
            )

    def test_a_case_that_could_not_trim_is_not_counted_as_trimmed(self):
        r = self.rehearse(trimming="on", result_cache="on")
        real = kb.run_process
        calls = []

        def spy(command, cwd, env, timeout, drop=False):
            code, out, timed_out = real(command, cwd, env, timeout, drop)
            if "code" in command and "--timeout" in command:
                calls.append(1)
                if len(calls) == 2:
                    out += "Keeplane " + kb.TRIM_UNAVAILABLE + " here.\n"
            return code, out, timed_out

        with unittest.mock.patch.object(kb, "run_process", spy):
            r.run()
        flags = [x["trimmed"] for x in r.results["runs"]]
        self.assertEqual(flags, [True, False, True])
        off = self.rehearse()
        off.run()
        self.assertTrue(all("trimmed" not in x for x in off.results["runs"]))

    def test_the_requests_of_a_case_are_the_change_in_the_usage_answer(self):
        def answer(n):
            return json.dumps(
                {"models": [{"model": "m", "this_month": {"requests": n}}, {"model": "k", "this_month": {"requests": 2}}]}
            )

        self.assertEqual(kb.requests_total(answer(5)), 7)
        self.assertIsNone(kb.requests_total("nope"))
        self.assertIsNone(
            kb.requests_total(json.dumps({"models": [{"model": "m", "this_month": {}}]}))
        )

    def test_only_the_cache_on_with_trimming_off_is_refused_and_the_results_say_which(self):
        with self.assertRaises(kb.BacktestError):
            kb.check_switches("off", "on")
        r = self.rehearse(trimming="off", result_cache="on")
        with self.assertRaises(kb.BacktestError):
            r.run()
        self.assertFalse(r.log.exists())  # nothing was run
        for trimming, cache in (("on", "on"), ("off", "off"), ("on", "off")):
            kb.check_switches(trimming, cache)
        with self.assertRaises(kb.BacktestError):
            kb.check_switches("yes", "yes")

    def prices(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return BudgetTests().prices(tmp.name, "1", "1")

    def test_the_condition_without_alone_gets_the_whole_limit_and_no_build(self):
        plan = kb.plan_budget(
            5, False, self.prices(), "claude-test", 20, condition="without"
        )
        self.assertEqual(plan["conditions"], ["without"])
        self.assertEqual(plan["build_reserve"], "0.00")
        self.assertEqual(plan["job_share"], "5.00")
        self.assertEqual(plan["expected_cost"], "3.37")
        # No reserve to cover: a limit below the old reserve is fine for one job.
        small = kb.plan_budget(
            Decimal("3.5"), False, self.prices(), "claude-test", 20, condition="without"
        )
        self.assertEqual(small["job_share"], "3.50")
        with self.assertRaises(kb.BacktestError):
            kb.plan_budget(
                3, False, self.prices(), "claude-test", 20, condition="without"
            )
        # The default plan is as it was.
        both = kb.plan_budget(25, False, self.prices(), "claude-test", 20)
        self.assertEqual(both["conditions"], ["with", "without"])
        self.assertEqual(both["build_reserve"], "0.50")
        self.assertEqual(both["job_share"], "12.25")

    def test_the_condition_without_alone_cannot_reuse_a_kept_run(self):
        with self.assertRaises(kb.BacktestError):
            kb.plan_budget(
                5, True, self.prices(), "claude-test", 20, condition="without"
            )
        with self.assertRaises(kb.BacktestError):
            kb.check_switches("off", "off", "without", reuse_baseline=True)


class CompareTests(unittest.TestCase):
    """The report compared with a kept run, over recorded results."""

    def results(self, f1s, cost="1", **extra):
        runs = [run_record(pr, "without", f, tokens=int(Decimal(cost) * 1000)) for pr, f in f1s.items()]
        return {
            "model": "claude-haiku-4-5",
            "base_commit": "b" * 40,
            "cutoff_commit": "c" * 40,
            "cases_sha256": "a" * 64,
            "timeout": 300,
            "price_list_date": "2026-11-09",
            "rates": {"new": "1", "write": "1.25", "read": "0.1", "output": "5"},
            "conditions": ["without"],
            "case_count": len(runs),
            "stopped": None,
            "runs": runs,
            "cases": [
                {"pr": pr, "scored_files": ["x"], "requirement": f"Fix {pr}"} for pr in f1s
            ],
            **extra,
        }

    def key(self, **extra):
        return {
            "model": "claude-haiku-4-5",
            "cases_sha256": "a" * 64,
            "cutoff": "c" * 40,
            "sandbox": kb.SANDBOX,
            "runtime_version": "2.0.27",
            "runtime_settings_sha256": "1" * 64,
            "per_case_timeout": 300,
            **extra,
        }

    def section(self, this, this_key, kept, kept_key):
        return "\n".join(kb.comparison_section(this, this_key, kept, kept_key, "48822882056"))

    def test_the_comparison_lists_matching_and_differing_key_fields(self):
        text = self.section(
            self.results({1: 1.0}, trimming="on", result_cache="on"),
            self.key(relay_sha256="2" * 64, runtime_settings_sha256="3" * 64, trimming="on", result_cache="on"),
            self.results({1: 1.0}),
            self.key(relay_sha256="9" * 64),
        )
        self.assertIn("run 48822882056 without the knowledge base", text)
        self.assertRegex(text, r"\| Model \| claude-haiku-4-5 \| claude-haiku-4-5 \| matches \|")
        self.assertRegex(text, r"\| Cases hash \|[^\n]*\| matches \|")
        self.assertRegex(text, r"\| Cutoff \|[^\n]*\| matches \|")
        self.assertRegex(text, r"\| Sandbox \|[^\n]*\| matches \|")
        self.assertRegex(text, r"\| Runtime version \|[^\n]*\| matches \|")
        self.assertRegex(text, r"\| Relay and tool server \| 222222222222 \| 999999999999 \| differs \(222222222222 vs 999999999999\) \|")
        self.assertRegex(text, r"\| Runtime settings \| 333333333333 \| 111111111111 \| differs")

    def test_a_field_an_older_run_did_not_record_is_not_recorded_never_matching(self):
        old_key = self.key()
        del old_key["sandbox"]
        text = self.section(
            self.results({1: 1.0}), self.key(relay_sha256="2" * 64, trimming="off"),
            self.results({1: 1.0}), old_key,
        )
        self.assertRegex(text, r"\| Sandbox \| [^|]*\| not recorded \| not recorded \|")
        self.assertRegex(text, r"\| Relay and tool server \| 222222222222 \| not recorded \| not recorded \|")
        self.assertRegex(text, r"\| Trimming \| off \| not recorded \| not recorded \|")
        # A run that has no key at all still compares from its results.
        text = self.section(self.results({1: 1.0}), None, self.results({1: 1.0}), None)
        self.assertRegex(text, r"\| Model \|[^\n]*\| matches \|")
        self.assertRegex(text, r"\| Cutoff \|[^\n]*\| matches \|")

    def test_cost_by_kind_f1_and_timeouts_are_listed_for_both_runs(self):
        this = self.results({1: 1.0, 2: 0.5, 4: 0.2}, cost="1")
        this["runs"][0]["timed_out"] = True
        this["runs"][0]["tool_stats"] = {"recalls": 2, "cache_hits": 3, "cache_misses": 1}
        this["runs"][1]["tool_stats"] = {"recalls": 1, "cache_hits": 0, "cache_misses": 4}
        this["runs"][2]["tool_stats"] = {"recalls": 0, "cache_hits": 1, "cache_misses": 1}
        kept = self.results({1: 0.5, 2: 0.5, 3: 1.0}, cost="2")
        text = self.section(this, self.key(), kept, self.key())
        # Only #1 and #2 are in both runs.
        self.assertIn("Compared on 2 cases both runs have (this run 3, kept run 3)", text)
        self.assertIn("| New input tokens / cost | 2,000 / $2.0000 | 4,000 / $4.0000 |", text)
        self.assertIn("| Estimate | $2.0000 | $4.0000 |", text)
        self.assertIn("| Mean F1 | 0.750 | 0.500 |", text)
        self.assertIn("| Timeouts | 1 | 0 |", text)
        self.assertIn("| Seconds | 2.0 | 2.0 |", text)
        self.assertIn("| Recalls | 3 | not recorded |", text)
        self.assertIn("| Result cache hits | 3 | not recorded |", text)
        self.assertIn("| Requests | not recorded | not recorded |", text)
        self.assertNotIn("Trimmed characters", text)
        self.assertIn("| Cases that ran trimmed | not recorded | not recorded |", text)
        self.assertIn("| #1 | 1.00 | 0.50 | +0.50 |", text)
        self.assertIn("| #2 | 0.50 | 0.50 | +0.00 |", text)
        self.assertIn("Only this run has: #4.", text)
        self.assertIn("Only the kept run has: #3.", text)
        self.assertNotIn("| #3 |", text)
        self.assertNotIn("| #4 |", text)
        # This run planned 3 cases and 2 are shared: no verdict.
        self.assertIn("Estimate on the shared cases: this run $2.0000, kept run $4.0000: no verdict.", text)
        for kind in ("Cache write", "Cache read", "Output"):
            self.assertIn(kind, text)

    def git_repo(self, tmp):
        repo = Path(tmp) / "kept"
        repo.mkdir()
        env = {**GIT_ENV}

        def git(*args):
            subprocess.run(
                ["git", "-C", str(repo), *args], check=True, capture_output=True, env=env
            )

        git("init", "-q")
        flow = repo / ".github/workflows"
        flow.mkdir(parents=True)
        cli = repo / "components/cli"
        cli.mkdir(parents=True)
        (flow / "knowledge-backtest.yml").write_text(
            "iptables -I OUTPUT -m owner --uid-owner 65534 ! -o lo -j REJECT\n"
            "docker run --user 65534:65534 x\n"
        )
        (cli / "usage_relay.py").write_text("old relay\n")
        git("add", "-A")
        git("commit", "-q", "-m", "old")
        old = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True
        ).stdout.strip()
        (cli / "result_trim.py").write_text("trim\n")
        git("add", "-A")
        git("commit", "-q", "-m", "new")
        new = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True
        ).stdout.strip()
        return repo, old, new

    def test_what_an_older_key_lacks_is_worked_out_from_its_commit_and_labelled(self):
        with TemporaryDirectory() as tmp:
            repo, old, new = self.git_repo(tmp)
            derived = kb.derive_commit_fields(old, repo)
            self.assertEqual(derived["sandbox"], kb.SANDBOX)
            self.assertEqual(
                (derived["trimming"], derived["result_cache"]), ("off", "off")
            )
            later = kb.derive_commit_fields(new, repo)
            self.assertNotIn("trimming", later)  # the file exists there
            self.assertNotEqual(later["relay_sha256"], derived["relay_sha256"])
            # A commit that is not there, or not a hash, gives nothing.
            self.assertEqual(kb.derive_commit_fields("0" * 40, repo), {})
            self.assertEqual(kb.derive_commit_fields("HEAD; x", repo), {})
            old_key = self.key()
            del old_key["sandbox"]
            this_key = self.key(
                relay_sha256=kb.relay_hash(), trimming="on", result_cache="on"
            )
            text = "\n".join(
                kb.comparison_section(
                    self.results({1: 1.0}, trimming="on", result_cache="on"),
                    this_key,
                    self.results({1: 1.0}),
                    old_key,
                    "48822882056",
                    derived,
                )
            )
        self.assertRegex(
            text, r"\| Sandbox \|[^\n]*\(derived from the kept commit\) \| matches \|"
        )
        self.assertRegex(text, r"\| Relay and tool server \|[^\n]*\(derived[^\n]*\| differs \(")
        self.assertRegex(text, r"\| Trimming \| on \| off \(derived[^\n]*\| differs \(on vs off\) \|")
        self.assertRegex(text, r"\| Result cache \| on \| off \(derived[^\n]*\| differs")

    def test_a_kept_run_with_a_case_that_cannot_be_read_is_refused(self):
        good = run_record(1, "without", 0.5)
        self.assertTrue(kb.valid_kept_record(good))
        for bad in (
            {**good, "pr": "1"},
            {**good, "pr": True},
            {**good, "f1": "high"},
            {**good, "cost_usd": 1.5},
            {**good, "cost_usd": "NaN"},
            {**good, "cost_parts": {"new": "x", "write": "0", "read": "0", "output": "0"}},
            {**good, "cost_parts": {"new": "1"}},
            {**good, "output_tokens": "10"},
            {**good, "condition": "other"},
            "text",
        ):
            self.assertFalse(kb.valid_kept_record(bad), msg=str(bad))
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "results.json").write_text(
                json.dumps(self.results({1: 0.5}) | {"runs": [{**good, "pr": "x"}]})
            )
            with self.assertRaises(kb.BacktestError):
                kb.read_kept_for_comparison(tmp)

    def test_the_comparison_is_report_only_and_prints_inert_text(self):
        this = self.results({1: 1.0})
        text = self.section(
            this, self.key(model="x|y @name\n::error::z"), self.results({1: 1.0}), self.key()
        )
        self.assertIn("not reused", text)
        self.assertNotIn("\n::error::", text)
        self.assertNotIn("@name", text)
        self.assertEqual(len([ln for ln in text.splitlines() if ln.startswith("| Model")]), 1)

    def test_the_report_command_adds_the_section_from_a_kept_artifact(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            kept = root / "kept"
            kept.mkdir()
            (kept / "results.json").write_text(json.dumps(self.results({1: 0.5})))
            (kept / "baseline-key.json").write_text(
                json.dumps({"key": self.key(), "run_id": "48822882056"})
            )
            mine = root / "without.json"
            mine.write_text(json.dumps(self.results({1: 1.0}, trimming="on", result_cache="on")))
            this_key = root / "key.json"
            this_key.write_text(json.dumps({"key": self.key(trimming="on"), "run_id": "9"}))
            out = root / "out"
            args = [
                "--report", str(mine), "--out", str(out), "--run-id", "9",
                "--compare-run", "48822882056", "--compare-dir", str(kept),
                "--this-key", str(this_key),
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                kb.main(args)
            report = (out / "report.md").read_text()
            self.assertIn("## Comparison with run 48822882056", report)
            self.assertIn("| #1 | 1.00 | 0.50 | +0.50 |", report)
            merged = json.loads((out / "results.json").read_text())
            self.assertEqual(len(merged["runs"]), 1)  # the kept run is not merged in
            # A run ID that is not digits is refused.
            bad = [*args]
            bad[bad.index("--compare-run") + 1] = "1; rm"
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                kb.main(bad)
            # Without the option the report has no comparison.
            plain = ["--report", str(mine), "--out", str(root / "plain")]
            with contextlib.redirect_stdout(io.StringIO()):
                kb.main(plain)
            self.assertNotIn("Comparison", (root / "plain/report.md").read_text())


class CommandTests(unittest.TestCase):
    def test_the_module_runs_with_only_the_options_the_group_parser_names(self):
        # keeplane's own `knowledge backtest` parser names fewer options.
        args = argparse.Namespace(
            cases=None,
            model=None,
            out=None,
            knowledge=None,
            condition="both",
            max_cost=None,
            select=False,
        )
        with self.assertRaises(SystemExit) as stop:
            kb.run(args)
        self.assertEqual(stop.exception.code, 2)

    def test_selection_is_not_part_of_the_shipped_command(self):
        with self.assertRaises(SystemExit) as stop:
            kb.run(argparse.Namespace(select=True))
        self.assertEqual(stop.exception.code, 2)
        text = (ROOT / "components/cli/knowledge_backtest.py").read_text()
        self.assertNotIn("api.github.com", text)
        self.assertNotIn("urllib", text)

    def test_the_module_lists_its_options(self):
        done = subprocess.run(
            [
                sys.executable,
                str(ROOT / "components/cli/knowledge_backtest.py"),
                "--help",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0)
        for option in (
            "--cases",
            "--model",
            "--out",
            "--knowledge",
            "--index",
            "--condition",
            "--max-cost",
            "--report",
            "--plan",
            "--check-baseline",
            "--write-key",
        ):
            self.assertIn(option, done.stdout)


class WorkflowTests(unittest.TestCase):
    TEXT = (ROOT / ".github/workflows/knowledge-backtest.yml").read_text()

    def code(self):
        return "\n".join(
            ln for ln in self.TEXT.splitlines() if not ln.lstrip().startswith("#")
        )

    def job(self, name):
        order = ["plan", "key-before", "backtest", "key-after", "report"]
        text = self.code().split(f"\n  {name}:\n")[1]
        if name != "report":
            text = text.split(f"\n  {order[order.index(name) + 1]}:\n")[0]
        return text

    def test_a_half_that_did_not_finish_still_uploads_its_marker_and_the_report_goes_red(self):
        run = self.job("backtest")
        show = run.split("- name: Show and collect the results")[1].split("- uses:")[0]
        self.assertIn("not-finished.json", show)
        self.assertIn("build-usage-before.json", show.split("exit 1")[0])
        self.assertNotIn("secrets.", show)
        # The upload runs after a failure and holds no secret (the key file is removed
        # only in its own steps).
        upload = run.split("- uses: actions/upload-artifact")[1]
        self.assertIn("!cancelled()", upload.split("with:")[0])
        report = self.job("report")
        self.assertIn("--unfinished", report)
        self.assertIn("needs.plan.outputs.conditions", report)
        last = report.split("- name: Fail when a half did not finish")[1]
        self.assertIn("exit 1", last)
        self.assertLess(
            report.index("knowledge-backtest-${{ github.run_id }}"),
            report.index("Fail when a half did not finish"),
        )
        self.assertNotIn("secrets.", report)

    def test_it_starts_only_by_hand_with_the_inputs(self):
        trigger = self.code().split("\npermissions:")[0]
        self.assertIn("workflow_dispatch:", trigger)
        for event in ("pull_request", "push:", "schedule", "cron", "workflow_run"):
            self.assertNotIn(event, trigger)
        for name, default in (
            ("model", "claude-haiku-4-5"),
            ("max_total_usd", "25"),
            ("cutoff", "46d3716f09850139544a80c5a809d28d825c5570"),
            ("baseline_run", ""),
        ):
            self.assertIn(f"      {name}:", trigger)
            self.assertRegex(trigger, rf"default: \"?{default}\"?\n")
        self.assertNotIn("max_cost", trigger)
        self.assertIn("40-character commit SHA", self.TEXT)

    def test_the_cost_cap_input_is_optional_checked_in_the_plan_and_passed_on(self):
        trigger = self.code().split("\npermissions:")[0]
        self.assertRegex(
            trigger, r"      max_usd_per_case:\n(?:        .*\n)*?        default: \"\"\n"
        )
        self.assertRegex(
            trigger, r"      max_usd_per_case:\n(?:        .*\n)*?        required: false\n"
        )
        plan = self.job("plan")
        # The input reaches the shell only through env:, and is checked before any money.
        self.assertIn("REQUESTED_CASE_CAP: ${{ inputs.max_usd_per_case }}", plan)
        self.assertIn('case "$REQUESTED_CASE_CAP" in', plan)
        self.assertIn("*[!0-9.]*)", plan.split('case "$REQUESTED_CASE_CAP" in')[1].split("esac")[0])
        self.assertIn('${REQUESTED_CASE_CAP:+--max-case-usd "$REQUESTED_CASE_CAP"}', plan)
        self.assertIn("case_cap: ${{ steps.plan.outputs.case_cap }}", plan)
        self.assertIn('echo "case_cap=$REQUESTED_CASE_CAP"', plan)
        self.assertIn("--max-usd", plan)  # the CLI must offer it before any money
        backtest = self.job("backtest")
        self.assertEqual(backtest.count("CASE_CAP: ${{ needs.plan.outputs.case_cap }}"), 3)
        self.assertGreaterEqual(backtest.count('${CASE_CAP:+--max-case-usd "$CASE_CAP"}'), 3)
        self.assertIn("-e CASE_CAP", backtest)
        # The cap is part of what a kept run must match and of this run's key.
        fetch = backtest.split("- name: Fetch the kept run")[1].split("- name:")[0]
        self.assertIn('${CASE_CAP:+--max-case-usd "$CASE_CAP"}', fetch)
        key = backtest.split("- name: Write the run's key")[1].split("- name:")[0]
        self.assertIn('${CASE_CAP:+--max-case-usd "$CASE_CAP"}', key)
        # The input is never written into a script, only read from the environment.
        for text in (plan, backtest):
            self.assertNotIn("inputs.max_usd_per_case }}\"", text)
        self.assertEqual(self.code().count("inputs.max_usd_per_case"), 1)

    def test_the_cases_input_is_checked_in_the_plan_and_again_in_the_case_jobs(self):
        trigger = self.code().split("\npermissions:")[0]
        self.assertRegex(trigger, r"      cases:\n(?:        .*\n)*?        default: \"\"\n")
        plan = self.job("plan")
        self.assertIn("NAMED_CASES: ${{ inputs.cases }}", plan)
        self.assertIn("*[!0-9,\\ ]*)", plan)
        self.assertIn('--named-cases "$NAMED_CASES"', plan)
        self.assertIn('--named "$NAMED"', plan)
        self.assertIn("--no-result-cache", plan)
        backtest = self.job("backtest")
        self.assertIn("*[!0-9\\ ]*)", backtest)
        self.assertGreaterEqual(backtest.count('--named-cases "$NAMED"'), 3)
        # The kept run's cases are compared where it is fetched, before the build.
        fetch = backtest.split("- name: Fetch the kept run")[1].split("- name:")[0]
        self.assertIn('--check-baseline "$KEPT_DIR"', fetch)
        self.assertIn('--named-cases "$NAMED"', fetch)
        self.assertLess(
            backtest.index("- name: Fetch the kept run"),
            backtest.index("- name: Build the knowledge base"),
        )
        self.assertNotIn("inputs.cases", backtest)

    def test_the_kept_run_is_priced_with_the_jobs_price_list(self):
        backtest = self.job("backtest")
        fetch = backtest.split("- name: Fetch the kept run")[1].split("- name:")[0]
        self.assertIn('--price-list "$PRICE_LIST_FILE"', fetch)
        # The file is written and chosen in earlier steps of the same job.
        self.assertLess(
            backtest.index("- name: Choose the price list"),
            backtest.index("- name: Fetch the kept run"),
        )
        self.assertLess(
            backtest.index('echo "PRICE_LIST_FILE='),
            backtest.index("- name: Fetch the kept run"),
        )

    def test_the_secret_is_named_once_in_the_first_step_and_masked(self):
        # One secret for each provider, each named once, in the first step only.
        # Plus the two small jobs that read the OpenRouter key's usage (each in its first step).
        self.assertEqual(self.TEXT.count("secrets."), 4)
        self.assertEqual(self.TEXT.count("secrets.LIVE_ANTHROPIC_API_KEY"), 1)
        self.assertEqual(self.TEXT.count("secrets.LIVE_OPENAI_COMPATIBLE_API_KEY"), 3)
        first_step = self.job("backtest").split("- uses:")[0]
        self.assertIn("secrets.LIVE_ANTHROPIC_API_KEY", first_step)
        self.assertIn("secrets.LIVE_OPENAI_COMPATIBLE_API_KEY", first_step)
        self.assertIn("::add-mask::", first_step)
        self.assertIn("chmod 600", first_step)
        self.assertIn("::notice", first_step)
        self.assertIn("GITHUB_STEP_SUMMARY", first_step)
        self.assertNotIn("secrets.", self.TEXT.split("\n  report:\n")[1])
        self.assertNotIn("secrets.", self.job("plan"))

    def test_nothing_unverified_is_used_and_the_pins_are_the_proven_ones(self):
        self.assertNotIn("download-artifact", self.TEXT)
        for action in self.TEXT.split("uses: ")[1:]:
            self.assertRegex(action, r"^[\w./-]+@[0-9a-f]{40} # v")
        self.assertIn("gh run download", self.TEXT)
        self.assertIn(
            "19883929aff7834d777af1618a811d4d1352a46c02df3ba11aad8cafc2faf93e",
            self.TEXT,
        )

    def test_the_run_gets_no_key_and_no_artifact_holds_one(self):
        for upload in self.TEXT.split("actions/upload-artifact")[1:]:
            self.assertNotIn("anthropic.key", upload.split("retention-days")[0])
        for step in ("Build the knowledge base", "Run the cases"):
            text = self.TEXT.split(f"- name: {step}")[1].split("      - name:")[0]
            self.assertNotIn("secrets.", text)
            self.assertNotIn("KEY", text)
            self.assertNotIn("docker.sock", text)
            self.assertIn("/root/src:ro", text)
            self.assertIn("chmod 0700 /root", text)
        self.assertNotIn("--keep-privileges", self.TEXT)
        self.assertIn("--sandbox-users", self.TEXT)

    def test_the_target_repo_is_cloned_outside_the_workspace_with_full_blobs(self):
        job = self.job("backtest")
        self.assertIn("https://github.com/apache/dolphinscheduler", self.TEXT)
        clone = job.split("- name: Clone the target repo")[1].split("      - name:")[0]
        self.assertIn("$TARGET_DIR", clone)
        self.assertIn("TARGET_DIR=$RUNNER_TEMP/target", job)
        self.assertIn("--depth 3000", clone)
        self.assertNotIn("--filter", clone)
        self.assertNotIn("blob:none", self.TEXT)
        self.assertIn("/root/target:ro", job)
        self.assertNotIn("fetch-depth", clone)
        self.assertIn("fetch-depth: 0", self.TEXT)  # the checkout that diffs
        self.assertNotIn(
            "GITHUB_TOKEN: ${{ github.token }}\n          CUTOFF", self.TEXT
        )
        # The cases are chosen once, in the secret-free plan job, and downloaded.
        self.assertNotIn("select_backtest_cases", job)
        self.assertIn("backtest-cases-$GITHUB_RUN_ID", job)
        self.assertIn("select_backtest_cases", self.job("plan"))
        self.assertNotIn("pull-requests", self.TEXT)

    def test_the_plan_job_fetches_each_pull_requests_text_with_its_own_token(self):
        plan = self.job("plan")
        self.assertIn(
            "permissions:\n      contents: read\n      actions: read\n    outputs:", plan
        )
        self.assertNotIn("secrets.", plan)
        choose = plan.split("- name: Choose the cases and fetch")[1].split(
            "      - uses:"
        )[0]
        self.assertIn("GH_TOKEN: ${{ github.token }}", choose)
        self.assertIn('gh api "repos/apache/dolphinscheduler/pulls/$number"', choose)
        self.assertIn("set -eu", choose)  # a failed fetch fails the plan
        self.assertIn("--pulls", choose)
        self.assertIn("-ne 3", choose)  # the script's status for a text it needs
        upload = plan.split("name: backtest-cases-")[1].split("if-no-files-found")[0]
        self.assertIn("cases/cases.md", upload)
        self.assertLess(
            plan.index("Check the inputs and plan"), plan.index("Clone the target repo")
        )
        # Both case jobs check the plan chose its cases at their cutoff.
        job = self.job("backtest")
        self.assertIn('[ "$chosen" = "$CUTOFF" ]', job)
        self.assertIn("gh run download", job.split("Get the cases the plan chose")[1])

    def test_git_is_told_the_runner_owned_clone_is_safe_before_the_build_fetch(self):
        build = (
            self.job("backtest")
            .split("- name: Build the knowledge base")[1]
            .split("      - name:")[0]
        )
        trust = 'git config --global --add safe.directory "*"'
        self.assertIn(trust, build)
        self.assertLess(build.index(trust), build.index(" fetch -q"))

    def test_the_plan_job_proves_the_index_options_before_any_paid_job(self):
        plan = self.job("plan")
        check = plan.split("- name: Check the CLI offers the index options")[1].split(
            "      - name:"
        )[0]
        for text in ("code --help", "knowledge build --help", "knowledge serve --help"):
            self.assertIn(text, check)
        self.assertIn("--knowledge", check)
        self.assertIn("--index", check)
        self.assertIn("exit 1", check)
        self.assertLess(
            plan.index("Check the CLI offers"), plan.index("Check the inputs and plan")
        )
        self.assertNotIn("secrets.", plan)
        # Both case jobs (with and without) wait for it.
        self.assertIn("needs: [plan, key-before]", self.job("backtest"))

    def test_the_kept_run_must_be_this_workflow_by_hand_on_this_commit_and_repo(self):
        fetch = (
            self.job("backtest")
            .split("- name: Fetch the kept run")[1]
            .split("      - name:")[0]
        )
        self.assertIn('actions/runs/$BASELINE_RUN"', fetch)
        for text in (
            "workflow_dispatch",
            "--kept-commit",
            "head_repository.full_name",
            ".github/workflows/knowledge-backtest.yml",
        ):
            self.assertIn(text, fetch)
        self.assertLess(fetch.index("actions/runs"), fetch.index("gh run download"))
        self.assertLess(fetch.index("gh run download"), fetch.index("--check-baseline"))

    def test_the_report_job_revalidates_the_baseline_run(self):
        report = self.job("report")
        self.assertIn("baseline_run is a run ID: digits only", report)
        self.assertLess(report.index("digits only"), report.index("gh run download"))

    def test_a_single_quoted_container_script_has_no_apostrophe_inside(self):
        import re

        bodies = re.findall(r"sh -euc '(.*?)\n\s*'\n", self.TEXT, re.DOTALL)
        self.assertEqual(len(bodies), 2)  # the build and the cases
        for body in bodies:
            self.assertNotIn("'", body)
        # The closing quote is the last line of each docker run command.
        for step in ("Build the knowledge base", "Run the cases"):
            run = self.TEXT.split(f"- name: {step}")[1].split("      - name:")[0]
            self.assertRegex(
                run, r"\n            '\n(?:\s*#.*\n)*\s*$|\n            '\n$"
            )

    def test_every_run_script_is_valid_shell(self):
        import re
        import tempfile

        text = "\n".join(
            ln for ln in self.TEXT.splitlines() if not ln.lstrip().startswith("#")
        )
        scripts = re.findall(
            r"\n        run: \|\n((?:          .*\n|\n)+)", text + "\n"
        )
        self.assertGreater(len(scripts), 10)
        for script in scripts:
            body = re.sub(r"\$\{\{.*?\}\}", "X", script)
            with tempfile.NamedTemporaryFile("w", suffix=".sh") as handle:
                handle.write(body)
                handle.flush()
                done = subprocess.run(
                    ["bash", "-n", handle.name],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            self.assertEqual(done.returncode, 0, done.stderr + "\n" + body[:200])

    def test_the_input_text_gives_the_current_build_reserve(self):
        self.assertIn("the build gets 0.50", self.TEXT)
        self.assertNotIn("the build gets 1 ", self.TEXT)

    def test_the_plan_summary_states_how_the_limit_works(self):
        plan = self.job("plan")
        for text in (
            "enforced before each case $HOLD_TEXT",
            'HOLD_TEXT="with a 25% margin over the dearest case so far"',
            "by holding back the case cost cap plus an allowance for requests in flight",
            "it is not a bound, a case can pass its cap by more",
            "after each case by a projection",
            "stops at once",
            "A case cannot be stopped mid-run",
            "about \\$0.85 with the knowledge base and \\$1.24 without",
            "assuming prompt caching: 85% of the input read again, 10% stored for reuse and 5% new",
            "The projection stop after each case uses the cost counted for the limit",
        ):
            self.assertIn(text, plan)

    def test_the_report_is_printed_with_every_line_indented(self):
        code = self.code()
        self.assertNotIn('cat "$RESULTS/run/report.md"', code)
        self.assertNotIn('cat "$out/report.md"', code)
        self.assertIn("sed 's/^/  /' \"$RESULTS/run/report.md\"", code)
        self.assertIn(
            'sed \'s/^/  /\' "$out/report.md" >> "$GITHUB_STEP_SUMMARY"', code
        )

    def test_the_build_gets_only_the_base_ancestry_and_cases_get_the_full_clone(self):
        build = (
            self.job("backtest")
            .split("- name: Build the knowledge base")[1]
            .split("      - name:")[0]
        )
        self.assertIn("matrix.condition == 'with'", build)
        self.assertIn("knowledge build --commit", build)
        self.assertIn("--index", build)
        self.assertIn("fetch -q --no-tags --update-shallow", build)
        self.assertNotIn("clone", build)  # the build user never gets later commits

    def test_two_conditions_run_in_parallel_each_with_its_own_preview(self):
        job = self.job("backtest")
        self.assertIn("matrix:", job)
        self.assertIn("fromJSON(needs.plan.outputs.conditions)", job)
        self.assertIn("KEEPLANE_REAL_PROVIDERS=1", job)
        self.assertIn("grep -qi 'real provider'", job)
        self.assertIn("--condition", job)
        self.assertIn('--max-cost "$JOB_SHARE"', job)
        self.assertIn("--index", job)

    def test_the_models_outside_network_is_cut_and_proven_cut(self):
        text = self.TEXT
        self.assertIn(
            "iptables -I OUTPUT -m owner --uid-owner 65534 ! -o lo -j REJECT", text
        )
        self.assertIn(
            "ip6tables -I OUTPUT -m owner --uid-owner 65534 ! -o lo -j REJECT", text
        )
        proof = text.split("- name: Prove the model has no outside network")[1].split(
            "      - name:"
        )[0]
        self.assertIn("--user 65534:65534", proof)
        self.assertIn("sys.exit", proof)
        self.assertIn("127.0.0.1", proof)
        for later in ("- name: Build the knowledge base", "- name: Run the cases"):
            self.assertLess(text.index("- name: Prove the model"), text.index(later))

    def test_the_without_run_is_kept_for_90_days_and_can_be_reused(self):
        job = self.job("backtest")
        self.assertIn(
            "retention-days: ${{ matrix.condition == 'without' && 90 || 30 }}", job
        )
        self.assertIn("baseline-key.json", job)
        self.assertIn("--write-key", job)
        self.assertIn("--check-baseline", job)
        self.assertIn("baseline_run", self.TEXT)
        fetch = job.split("- name: Fetch the kept run")[1].split("      - name:")[0]
        self.assertIn("gh run download", fetch)
        self.assertIn("BASELINE_RUN", fetch)
        self.assertIn("[!0-9]", self.TEXT)  # the run ID is digits only
        # The kept run is checked before the preview starts or anything is paid.
        self.assertLess(
            job.index("- name: Fetch the kept run"),
            job.index("- name: Start the Docker preview"),
        )
        self.assertIn("actions: read", job)
        plan = self.job("plan")
        self.assertIn("reuse", plan)

    def test_the_spending_limit_is_planned_before_the_first_paid_step(self):
        plan = self.job("plan")
        self.assertIn("--plan", plan)
        self.assertIn("GITHUB_STEP_SUMMARY", plan)
        self.assertIn("conditions=", plan)
        self.assertIn("job_share", plan)
        self.assertIn("needs: [plan, key-before]", self.job("backtest"))
        self.assertIn("--reserve", self.job("backtest"))
        self.assertNotIn("secrets.", plan)

    def test_permissions_are_per_job_and_the_top_has_no_extra(self):
        top = self.TEXT.split("\njobs:")[0]
        self.assertNotIn("actions: read", top)
        self.assertIn("permissions:\n  contents: read", top)

    def test_the_report_job_compares_the_cases_then_writes_log_summary_and_artifact(
        self,
    ):
        job = self.job("report")
        self.assertIn("needs: [plan, backtest]", job)
        self.assertIn("actions: read", job)
        self.assertIn("sha256sum", job)
        self.assertIn("chose different cases", job)
        self.assertIn("--report", job)
        self.assertIn("--build-usage", job)
        self.assertIn("--earlier-keys", job)
        self.assertIn("--baseline-run", job)
        self.assertIn("GITHUB_STEP_SUMMARY", job)

    def test_the_new_inputs_default_to_the_old_behaviour(self):
        trigger = self.code().split("\npermissions:")[0]
        for name, default in (
            ("trimming", "off"),
            ("result_cache", "off"),
            ("conditions", "both"),
            ("compare_run", ""),
        ):
            block = re.split(r"\n      \S", trigger.split(f"\n      {name}:\n")[1])[0]
            self.assertRegex(block + "\n", rf"default: \"?{default}\"?\n")
        for name in ("trimming", "result_cache"):
            self.assertIn("- \"on\"", trigger.split(f"\n      {name}:\n")[1])
        self.assertIn("workflow_dispatch:", trigger)
        for event in ("pull_request", "push:", "schedule", "cron", "workflow_run"):
            self.assertNotIn(event, trigger)
        # Only the first step of the case jobs sees a secret (one for each
        # provider), and none of the new inputs goes near it or into a container's
        # key-like names.
        self.assertEqual(self.TEXT.count("secrets."), 4)
        for step in ("Build the knowledge base", "Run the cases"):
            text = self.TEXT.split(f"- name: {step}")[1].split("      - name:")[0]
            self.assertNotIn("KEY", text)
        cases = self.TEXT.split("- name: Run the cases")[1].split("      - name:")[0]
        self.assertIn('--trimming "$TRIMMING" --result-cache "$RESULT_CACHE"', cases)
        self.assertIn("-e TRIMMING -e RESULT_CACHE", cases)
        for step in ("Write the run's key", "Fetch the kept run"):
            text = self.TEXT.split(f"- name: {step}")[1].split("      - name:")[0]
            self.assertIn('--trimming "$TRIMMING"', text)
        # Never inline an input in a script.
        for script in self.code().split("run: |")[1:]:
            self.assertNotIn("${{ inputs.", script.split("\n      - ")[0].split("\n        env:")[0])
        # The without-only run keeps its key for the list of earlier paid runs.
        self.assertIn("""needs.plan.outputs.conditions == '["without"]'""", self.job("backtest"))

    def test_the_plan_checks_the_new_inputs_and_the_cli_before_any_paid_job(self):
        plan = self.job("plan")
        check = plan.split("- name: Check the CLI offers the index options")[1].split(
            "      - name:"
        )[0]
        self.assertIn("--no-trim", check)
        self.assertIn("--trim'", check)
        step = plan.split("- name: Check the inputs and plan the spending")[1].split(
            "      - name:"
        )[0]
        for text in (
            "trimming is on or off",
            "result_cache is on or off",
            "conditions is both or without",
            "compare_run is a run ID: digits only",
            "baseline_run reuses a result without the knowledge base",
            '--condition "$CONDITIONS_INPUT"',
            '--trimming "$TRIMMING" --result-cache "$RESULT_CACHE"',
            "There is no build and no job with the knowledge base",
            "kept run 48822882056 without it, about \\$0.1685",
            "compare_run and baseline_run are two different kept runs",
            "actions/runs/$COMPARE_RUN\"",
            "workflow_dispatch",
            "head_repository.full_name",
            "backtest-without-$COMPARE_RUN",
            "(.expired | not)",
        ):
            self.assertIn(text, step)
        self.assertIn("trimming=$TRIMMING", step)
        self.assertNotIn("secrets.", plan)

    def test_the_report_job_checks_the_run_it_compares_with(self):
        report = self.job("report")
        self.assertIn("compare_run is a run ID: digits only", report)
        step = report.split('if [ -n "$COMPARE_RUN" ]; then')[1].split("\n          fi\n")[0]
        for text in (
            'actions/runs/$COMPARE_RUN"',
            "workflow_dispatch",
            "head_repository.full_name",
            ".github/workflows/knowledge-backtest.yml",
            'backtest-without-$COMPARE_RUN',
            "--compare-dir",
            "--this-key",
            "--compare-commit",
        ):
            self.assertIn(text, step)
        self.assertLess(
            report.index("compare_run is a run ID"), report.index("gh run download")
        )
        self.assertLess(step.index("actions/runs"), step.index("gh run download"))
        self.assertNotIn("secrets.", report)
        self.assertIn("fetch-depth: 0", report.split("- name: Write the report")[0])

    def test_models_are_always_removed_before_the_preview_stops(self):
        body = self.job("backtest")
        self.assertLess(
            body.index("- name: Remove the models"),
            body.index("- name: Stop the disposable"),
        )
        step = body.split("- name: Remove the models")[1].split("- name:")[0]
        self.assertIn("always()", step)
        self.assertIn("--teardown", step)


if __name__ == "__main__":
    unittest.main()


class SharedCaseTests(unittest.TestCase):
    """The comparison totals only the cases both runs have (ADR 034 section 11)."""

    def section(self, this, kept):
        return "\n".join(kb.comparison_section(this, None, kept, None, "48822882056"))

    def results(self, costs):
        return CompareTests().results({pr: 1.0 for pr in costs}, cost="1") | {
            "runs": [
                run_record(pr, "without", 1.0, tokens=int(Decimal(c) * 1000))
                for pr, c in costs.items()
            ]
        }

    def test_two_cases_of_twenty_compare_on_the_two(self):
        kept = self.results({pr: "1" for pr in range(100, 120)})
        this = self.results({101: "1", 100: "2"})
        text = self.section(this, kept)
        self.assertIn("Compared on 2 cases both runs have (this run 2, kept run 20)", text)
        self.assertIn("Only the kept run has:", text)
        self.assertIn("| Estimate | $3.0000 | $2.0000 |", text)
        self.assertIn("Estimate on the shared cases: this run $3.0000, kept run $2.0000: above", text)

    def test_disjoint_sets_have_nothing_to_compare_and_no_verdict(self):
        text = self.section(self.results({1: "1"}), self.results({2: "1"}))
        self.assertIn("Compared on 0 cases both runs have (this run 1, kept run 1)", text)
        self.assertIn("nothing to compare", text)
        self.assertNotIn("Estimate on the shared cases", text)
        self.assertNotIn("| Estimate |", text)

    def test_one_shared_case_and_an_equal_cost_is_not_above(self):
        text = self.section(self.results({1: "1", 5: "9"}), self.results({1: "1", 6: "1"}))
        self.assertIn("Compared on 1 cases both runs have (this run 2, kept run 2)", text)
        self.assertIn("Only this run has: #5.", text)
        # This run planned 2 cases and only 1 is shared: no verdict.
        self.assertIn("planned 2 cases and was compared on 1", text)
        self.assertIn("this run $1.0000, kept run $1.0000: no verdict.", text)
        # With the planned count met, equal is not above.
        this = self.results({1: "1", 5: "9"})
        this["case_count"] = 1
        text = self.section(this, self.results({1: "1", 6: "1"}))
        self.assertIn("this run $1.0000, kept run $1.0000: not above", text)

    def test_a_stopped_run_has_no_verdict(self):
        # A run planned for five cases that the limit stopped after three.
        this = self.results({18800: "1", 18845: "1", 18866: "1"})
        this.update(
            case_count=5,
            named_cases=[18800, 18845, 18866, 18843, 18827],
            stopped="Stopped after PR #18866: test",
        )
        kept = self.results({pr: "1" for pr in (18800, 18845, 18866, 18843, 18827)})
        text = self.section(this, kept)
        self.assertIn("Compared on 3 cases both runs have", text)
        self.assertIn("planned 5 cases and was compared on 3", text)
        self.assertIn(": no verdict.", text)
        self.assertNotIn(": not above", text)
        self.assertNotIn(": above", text)
        # A run that finished, with the same shared cases, still gets one.
        kept["cases"] = json.loads(json.dumps(this["cases"]))
        this["stopped"] = None
        this["case_count"] = 3
        this["named_cases"] = [18800, 18845, 18866]
        self.assertIn(": not above", self.section(this, kept))

    def test_the_verdict_compares_exact_decimals_not_the_rounded_text(self):
        this, kept = self.results({1: "1"}), self.results({1: "1"})
        this["runs"][0]["cost_usd"] = "1.00004"
        kept["runs"][0]["cost_usd"] = "1.00001"
        text = self.section(this, kept)
        self.assertIn("this run $1.0000, kept run $1.0000: above", text)

    def test_a_charged_or_unpriced_shared_case_gives_no_verdict(self):
        this = self.results({1: "1"})
        this["runs"][0]["charged"] = True
        self.assertIn("no verdict", self.section(this, self.results({1: "1"})))
        kept = self.results({1: "1"})
        kept["runs"][0]["cost_usd"] = None
        text = self.section(self.results({1: "1"}), kept)
        self.assertIn("not known for every case", text)
        self.assertNotIn(": not above", text)

    def test_cases_with_other_text_have_no_verdict(self):
        this, kept = self.results({1: "1"}), self.results({1: "1"})
        kept["cases"][0]["requirement"] = "Something else"
        text = self.section(this, kept)
        self.assertIn("differ between the two runs", text)
        self.assertIn("kept run $1.0000: no verdict.", text)


class NamedCaseTests(unittest.TestCase):
    def test_the_input_is_checked(self):
        self.assertEqual(kb.parse_named_cases("18800 18845,18866,  18843"), [18800, 18845, 18866, 18843])
        self.assertEqual(kb.parse_named_cases(""), [])
        self.assertEqual(kb.parse_named_cases(None), [])
        for bad in ("12a", "-5", "1.5", "0", "007", "1;2", "1\n2", "1 1", "1,2,1",
                    " ".join(str(n) for n in range(1, 22)), "99999999999"):
            with self.assertRaises(kb.BacktestError, msg=bad):
                kb.parse_named_cases(bad)
        self.assertEqual(len(kb.parse_named_cases(" ".join(str(n) for n in range(1, 21)))), 20)

    def test_a_pull_request_the_normal_choice_does_not_pick_is_refused_by_name(self):
        cases = [{"pr": 5}, {"pr": 4}, {"pr": 3}]
        self.assertEqual([c["pr"] for c in kb.choose_named(cases, [3, 5])], [3, 5])
        with self.assertRaisesRegex(kb.BacktestError, "#9 "):
            kb.choose_named(cases, [3, 9])

    def test_the_selection_script_refuses_a_pull_request_not_chosen(self):
        with TemporaryDirectory() as tmp:
            repo, cutoff = make_history(tmp)
            pulls = Path(tmp) / "pulls"
            pulls.mkdir()
            for number, (title, body) in PULLS.items():
                (pulls / f"{number}.json").write_text(json.dumps({"title": title, "body": body}))
            args = ["--repo", str(repo), "--cutoff", cutoff, "--pulls", str(pulls),
                    "--cases", str(Path(tmp) / "cases.md"), "--count", "3"]
            self.assertEqual(sel.main(args), 0)
            whole = (Path(tmp) / "cases.md").read_bytes()
            chosen = [c["pr"] for c in kb.read_cases(Path(tmp) / "cases.md")["cases"]]
            self.assertEqual(sel.main([*args, "--named", f"{chosen[1]} {chosen[0]}"]), 0)
            self.assertEqual((Path(tmp) / "cases.md").read_bytes(), whole)  # same hash
            self.assertEqual(sel.main([*args, "--named", "999999"]), 2)
            self.assertEqual(sel.main([*args, "--named", "1 x"]), 2)

    def test_the_plan_counts_only_the_named_cases(self):
        with TemporaryDirectory() as tmp:
            BudgetTests().prices(tmp, "1", "1")
            prices = str(Path(tmp) / "p.json")
            options = argparse.Namespace(
                max_total_usd=Decimal(2), model="claude-test", trimming="on",
                result_cache="off", condition="without", reuse_baseline=False,
                price_list=prices, case_count=20, named_cases="18800 18845 18866 18843 18827",
            )
            plan = json.loads(kb.run_plan(options))
            self.assertEqual(plan["case_count"], 5)
            self.assertEqual(plan["named_cases"], "18800 18845 18866 18843 18827")
            self.assertEqual(plan["job_share"], "2.00")
            self.assertEqual(Decimal(plan["expected_cost"]), (kb.EXPECTED_WITHOUT_ONLY_PER_CASE * 5).quantize(Decimal("0.01")))
            options.named_cases = "1 2 1"
            with self.assertRaises(kb.BacktestError):
                kb.run_plan(options)
            # A kept run is allowed with named cases: it is checked when fetched, and
            # the plan counts only the named cases.
            options.named_cases, options.condition, options.reuse_baseline = "1 2", "both", True
            plan = json.loads(kb.run_plan(options))
            self.assertEqual(plan["case_count"], 2)
            self.assertEqual(plan["conditions"], ["with"])
            self.assertEqual(plan["job_share"], "1.50")

    def test_the_run_runs_only_the_named_cases_in_order_and_says_so(self):
        r = Rehearsal(self, {"with": [], "without": []}, trimming="on", result_cache="off")
        r.options.condition = "without"
        pr = [c["pr"] for c in r.cases]
        r.options.named_cases = f"{pr[2]} {pr[0]}"
        seen = []
        real = kb.run_process

        def spy(command, cwd, env, timeout, drop=False):
            if "code" in command and "--timeout" in command:
                seen.append((command, cwd, env))
            return real(command, cwd, env, timeout, drop)

        with unittest.mock.patch.object(kb, "run_process", spy):
            r.run()
        results = r.results
        self.assertEqual([x["pr"] for x in results["runs"]], [pr[2], pr[0]])
        self.assertIsNone(results["stopped"])
        self.assertEqual(results["case_count"], 2)
        self.assertEqual(results["named_cases"], [pr[2], pr[0]])
        self.assertEqual([c["pr"] for c in results["cases"]], [pr[2], pr[0]])
        # The whole cases file is hashed, as for a run of every case.
        self.assertEqual(results["cases_sha256"], kb.file_sha256(r.cases_file))
        key = kb.baseline_key(r.options, ["claude-test"])
        self.assertEqual(key["named_cases"], [pr[2], pr[0]])
        self.assertEqual(key["cases_sha256"], results["cases_sha256"])
        # Trimming on, cache off: no --no-trim, the cache-off flag, and a folder
        # beside the checkout (not inside it) for recall entries.
        for command, cwd, env in seen:
            self.assertNotIn("--no-trim", command)
            self.assertIn("--no-result-cache", command)
            folder = Path(env["KEEPLANE_RESULT_CACHE"])
            self.assertNotIn(Path(cwd), (folder, *folder.parents))
            self.assertEqual(folder.parent, Path(cwd).parent)
        self.assertTrue(all("tool_stats" in x for x in results["runs"]))
        # A named case the cases file doesn't hold stops the run before any case.
        bad = Rehearsal(self, {"with": [], "without": []})
        bad.options.condition, bad.options.named_cases = "without", "424242"
        with self.assertRaises(kb.BacktestError):
            bad.run()
        self.assertFalse(bad.log.exists())

    def test_the_set_of_cases_of_a_kept_run_is_compared_before_anything_else(self):
        cases = [{"pr": n} for n in (1, 2, 3)]
        same = {"named_cases": [2, 1], "runs": [{"pr": 1}, {"pr": 2}]}
        key = {"named_cases": [1, 2]}
        self.assertEqual([c["pr"] for c in kb.check_same_case_set(key, same, cases, [2, 1])], [2, 1])
        for kept_key, results, named in (
            (key, same, [1]),
            (key, same, [1, 2, 3]),
            ({}, {"runs": [{"pr": n} for n in (1, 2, 3)]}, [1, 2]),
            (key, {"named_cases": [1, 2], "runs": [{"pr": 1}, {"pr": 1}]}, [1, 2]),
            (key, {"named_cases": "12", "runs": []}, [1, 2]),
            ({"named_cases": [True, 2]}, same, [1, 2]),
        ):
            with self.assertRaises(kb.BacktestError):
                kb.check_same_case_set(kept_key, results, cases, named)
        # No cases named: every case of the file, as the kept run of all of them.
        self.assertEqual(len(kb.check_same_case_set({}, {"runs": [{"pr": n} for n in (1, 2, 3)]}, cases, [])), 3)


class SwitchCombinationTests(unittest.TestCase):
    def rehearse(self, **kw):
        r = Rehearsal(self, {"with": [], "without": []}, **kw)
        r.options.condition = "without"
        return r

    def commands(self, r):
        seen = []
        real = kb.run_process

        def spy(command, cwd, env, timeout, drop=False):
            if "code" in command and "--timeout" in command:
                seen.append((command, env))
            return real(command, cwd, env, timeout, drop)

        with unittest.mock.patch.object(kb, "run_process", spy):
            r.run()
        return seen

    def test_each_allowed_combination_gives_the_cli_the_right_flags(self):
        for trimming, cache, no_trim, no_cache, folder in (
            ("off", "off", True, False, False),
            ("on", "on", False, False, True),
            ("on", "off", False, True, True),
        ):
            seen = self.commands(self.rehearse(trimming=trimming, result_cache=cache))
            self.assertTrue(seen)
            for command, env in seen:
                self.assertEqual("--no-trim" in command, no_trim, (trimming, cache))
                self.assertEqual("--trim" in command, not no_trim, (trimming, cache))
                self.assertEqual("--no-result-cache" in command, no_cache, (trimming, cache))
                self.assertEqual("KEEPLANE_RESULT_CACHE" in env, folder, (trimming, cache))

    def test_usage_answers_give_the_trimmed_fields_and_never_stop_a_case(self):
        answer = json.dumps({"models": [], "savings": [
            {"provider": "anthropic", "model": "m", "this_month": {"trimming": {"used": 3, "tokens_saved": 25}}},
            {"provider": "other", "model": "k", "this_month": {"trimming": {"used": 2, "tokens_saved": None}}},
        ]})
        self.assertEqual(kb.trim_totals(answer), (5, 100))
        for bad in ("nope", json.dumps({"models": []}), json.dumps({"savings": None}),
                    json.dumps({"savings": [{"this_month": {}}]})):
            self.assertEqual(kb.trim_totals(bad), (0, 0))
        self.assertEqual(kb.trim_delta((1, 40), (5, 100)), (4, 60))
        self.assertEqual(kb.trim_delta(None, (5, 100)), (0, 0))
        self.assertEqual(kb.trim_delta((9, 9), (1, 1)), (0, 0))

    def test_each_case_record_carries_the_trimmed_fields(self):
        r = self.rehearse(trimming="on", result_cache="off")
        r.env["FAKE_TRIM"] = "3,25"
        r.run()
        for record in r.results["runs"]:
            self.assertEqual((record["trimmed_results"], record["trimmed_chars"]), (3, 100))
        text = (r.out / "report.md").read_text()
        self.assertIn("Trimmed results", text)
        self.assertIn("## Trimmed results by condition", text)
        section = text.split("## Trimmed results by condition")[1].split("## Per case")[0]
        for condition in {x["condition"] for x in r.results["runs"]}:
            row = [ln for ln in section.splitlines() if ln.startswith(f"| {condition} |")]
            self.assertEqual(len(row), 1, condition)
            cases = len([x for x in r.results["runs"] if x["condition"] == condition])
            self.assertEqual(row[0], f"| {condition} | {cases} | {3 * cases} |")
        plain = self.rehearse()
        plain.run()
        self.assertTrue(all(x["trimmed_results"] == 0 and x["trimmed_chars"] == 0 for x in plain.results["runs"]))

    def test_a_kept_record_without_the_trimmed_fields_is_still_valid(self):
        record = run_record(1, "without", 1.0)
        self.assertTrue(kb.valid_kept_record(record))
        self.assertTrue(kb.valid_kept_record({**record, "trimmed_results": 2, "trimmed_chars": 80}))
        self.assertFalse(kb.valid_kept_record({**record, "trimmed_results": "2"}))


class RefusedCaseTests(unittest.TestCase):
    """KBT-48 and KBT-49: a case the provider refused is not run, and its log keeps no words."""

    def rehearse(self, calls, **kw):
        r = Rehearsal(self, {"with": [], "without": []}, **kw)
        r.env["FAKE_REFUSE_CALLS"] = calls
        return r

    def test_a_refused_case_is_not_run_and_the_condition_stops(self):
        r = self.rehearse("3:402")
        r.run()
        runs = r.results["runs"]
        self.assertEqual(len(runs), 3)  # no case is started after the refusal
        refused = runs[2]
        self.assertEqual(refused["not_run"], "provider refused the request (HTTP 402)")
        self.assertEqual(refused["provider_status"], 402)
        self.assertFalse(runs[0].get("not_run"))
        stop = r.results["stopped"]
        self.assertIn(
            f"Stopped after PR #{refused['pr']}: the provider refused the request (HTTP 402)",
            stop,
        )
        self.assertNotIn("could not be estimated", stop)
        report = (r.out / "report.md").read_text()
        self.assertIn("not run: provider refused the request (HTTP 402)", report)
        self.assertIn(
            "No verdict: the provider refused the request (HTTP 402), so the run "
            "stopped before every case ran.",
            report,
        )

    def test_the_refused_case_is_in_no_mean_and_its_cost_is_counted(self):
        r = self.rehearse("3:402")
        r.env["FAKE_ANSWERS"] = json.dumps({"with": [], "without": []})
        r.run()
        runs = r.results["runs"]
        refused = runs[2]
        self.assertGreater(Decimal(refused["cost_usd"]), 0)  # what it spent is kept
        self.assertEqual(kb.spent(runs), sum(Decimal(x["cost_usd"]) for x in runs))
        report = (r.out / "report.md").read_text()
        totals = report.split("## Totals")[1].split("## ")[0]
        # Only the first case ran in both conditions: one case in each row.
        self.assertRegex(totals, r"\| With knowledge base \| 1 \|")
        self.assertRegex(totals, r"\| Without \| 1 \|")
        self.assertIn("n = 1,", report)
        self.assertIn("## Cases not run", report)
        self.assertIn(f"Spent on cases not run: {kb.dollars(refused['cost_usd'])}", report)
        row = [ln for ln in report.splitlines() if ln.startswith(f"| #{refused['pr']} |")
               and "not run:" in ln]
        self.assertEqual(len(row), 1)
        self.assertNotIn("0.00", row[0].split("|")[4])

    def test_every_refusal_status_gives_the_same(self):
        for status in (401, 402, 403, 429):
            with self.subTest(status=status):
                r = self.rehearse(f"2:{status}")
                r.run()
                runs = r.results["runs"]
                self.assertEqual(len(runs), 2)
                self.assertEqual(
                    runs[1]["not_run"], f"provider refused the request (HTTP {status})"
                )
                self.assertIn(
                    f"the provider refused the request (HTTP {status})", r.results["stopped"]
                )

    def test_a_server_error_or_a_timeout_is_still_a_scored_failure(self):
        r = self.rehearse("2:500")
        r.run()
        runs = r.results["runs"]
        self.assertEqual(len(runs), 6)
        self.assertFalse(any(x.get("not_run") for x in runs))
        self.assertEqual(runs[1]["f1"], 0.0)
        self.assertFalse(r.results["stopped"])
        t = Rehearsal(self, {"with": [], "without": []})
        t.env["FAKE_TIMEOUT_CALLS"] = "2"
        t.run()
        self.assertEqual(len(t.results["runs"]), 6)
        self.assertTrue(t.results["runs"][1]["timed_out"])
        self.assertFalse(any(x.get("not_run") for x in t.results["runs"]))

    def test_a_case_refused_in_one_condition_is_left_out_of_both_sides(self):
        r = self.rehearse("2:429")  # the first case's without run
        r.run()
        runs = r.results["runs"]
        self.assertEqual([x["condition"] for x in runs], ["with", "without"])
        report = (r.out / "report.md").read_text()
        totals = report.split("## Totals")[1].split("## ")[0]
        self.assertRegex(totals, r"\| With knowledge base \| 0 \|")
        self.assertRegex(totals, r"\| Without \| 0 \|")
        self.assertIn("## Cases that did not run in both conditions", report)
        # The two sides of the pass mark hold the same (no) cases.
        built = kb.build_report([r.results])
        self.assertIn("n = 0,", built)

    def test_a_late_refusal_after_a_readable_answer_keeps_the_score(self):
        r = self.rehearse("1:429")
        r.env["FAKE_REFUSE_AFTER_ANSWER"] = "1"
        first = r.cases[0]
        truth = kb.scored_files(r.repo, first["parent_commit"], first["commit"])
        r.env["FAKE_ANSWERS"] = json.dumps({"with": truth, "without": truth})
        r.run()
        runs = r.results["runs"]
        self.assertEqual(len(runs), 6)  # the job went on
        self.assertFalse(runs[0].get("not_run"))
        self.assertEqual(runs[0]["f1"], 1.0)

    def test_a_refusal_with_no_usage_costs_nothing_and_is_not_an_unknown_cost(self):
        r = self.rehearse("1:402")
        r.env["FAKE_REFUSE_NO_USAGE"] = "1"
        r.run()
        refused = r.results["runs"][0]
        self.assertEqual(refused["not_run"], "provider refused the request (HTTP 402)")
        self.assertEqual(refused["cost_usd"], "0")
        self.assertNotIn("could not be estimated", r.results["stopped"])
        self.assertEqual(len(r.results["runs"]), 1)

    def test_the_case_log_keeps_the_status_and_none_of_the_body(self):
        r = self.rehearse("1:402")
        r.run()
        pr = r.results["runs"][0]["pr"]
        text = (r.out / "logs" / f"pr-{pr}--with.log").read_text()
        self.assertIn('"status":402', text)
        for word in ("made-up refusal", "acct-0000", "user_made_up_0000", "response"):
            self.assertNotIn(word, text)
        self.assertNotIn("made-up", json.dumps(r.results))

    def test_a_kept_run_with_a_case_not_run_is_never_reused(self):
        record = run_record(1, "without", 0.0, not_run="provider refused the request (HTTP 402)")
        self.assertFalse(kb.valid_kept_record(record))
        results = {
            "conditions": ["without"],
            "stopped": None,
            "case_count": 1,
            "runs": [record],
        }
        with self.assertRaises(kb.BacktestError) as caught:
            kb.complete_baseline(results, [{"pr": 1}])
        self.assertIn("not run", str(caught.exception))


    def test_a_provider_refusal_has_the_exact_verdict_line_and_a_first_case_gives_n_a(self):
        r = self.rehearse("1:402")  # the very first case, in the with condition
        r.run()
        report = (r.out / "report.md").read_text()
        self.assertIn(
            "No verdict: the provider refused the request (HTTP 402), so the run "
            "stopped before every case ran.",
            report,
        )
        self.assertNotIn("Only one condition was run", report)
        totals = report.split("## Totals")[1].split("## ")[0]
        self.assertIn("| With knowledge base | 0 | n/a | n/a | n/a |", totals)
        self.assertNotIn("0.000", totals)

    def test_a_sign_in_expiry_and_a_model_not_allowed_are_not_provider_refusals(self):
        for cause, words in (
            ("sign_in", "the Keeplane sign-in expired"),
            ("not_allowed", "the project does not allow this model"),
        ):
            with self.subTest(cause=cause):
                r = Rehearsal(self, {"with": [], "without": []})
                r.env["FAKE_STOP_CALLS"] = f"3:{cause}"
                r.run()
                runs = r.results["runs"]
                self.assertEqual(len(runs), 3)  # the whole run stops
                self.assertEqual(runs[2]["not_run"], words)
                self.assertEqual(runs[2]["refusal"], cause)
                self.assertIsNone(runs[2]["provider_status"])
                self.assertEqual(
                    r.results["stopped"], f"Stopped after PR #{runs[2]['pr']}: {words}."
                )
                report = (r.out / "report.md").read_text()
                self.assertNotIn("provider refused", report)
                self.assertIn(f"No verdict: {words}, so the run stopped", report)
                self.assertIn(f"not run: {words}", report)
                # Not scored as a failure: no F1 0.00 counted in a mean.
                totals = report.split("## Totals")[1].split("## ")[0]
                self.assertRegex(totals, r"\| With knowledge base \| 1 \|")

    def test_a_refused_case_is_not_priced_as_a_timeout_or_an_unmetered_case(self):
        r = self.rehearse("3:402")
        with (
            unittest.mock.patch.object(kb.Runner, "price_timeout") as timeout,
            unittest.mock.patch.object(kb.Runner, "price_unmetered") as unmetered,
        ):
            r.run()
        self.assertEqual(timeout.call_count, 2)
        self.assertEqual(unmetered.call_count, 2)

    def test_the_comparison_with_a_kept_run_leaves_out_a_case_not_run(self):
        shared = SharedCaseTests()
        this = shared.results({1: "1", 2: "1"})
        kept = shared.results({1: "1", 2: "1"})
        this["runs"][0]["not_run"] = "provider refused the request (HTTP 402)"
        text = shared.section(this, kept)
        self.assertIn("Compared on 1 cases both runs have (this run 1, kept run 2)", text)


class LogScrubTests(unittest.TestCase):
    """KBT-49: a saved log keeps a refusal's status and none of the provider's words."""

    EVENT = {
        "type": "error",
        "timestamp": 1700000000,
        "error": {
            "type": "api_error",
            "message": "made-up message naming user_x",
            "status": 402,
            "headers": {"x-id": "acct-x"},
            "response": {"body": '{"user_id":"user_x"}'},
        },
    }

    def troubled(self, *lines):
        return log_scrub.scrub_log("\n".join(lines) + "\n", clean=False)

    def test_a_recorded_refusal_event_keeps_only_its_status(self):
        text = self.troubled("before", json.dumps(self.EVENT), "after")
        self.assertEqual(
            text.splitlines(),
            [
                "[1 lines of runtime text not kept]",
                '{"type":"error","timestamp":1700000000,"error":{"type":"api_error","status":402}}',
                "[1 lines of runtime text not kept]",
            ],
        )
        self.assertNotIn("user_x", text)

    def test_any_error_key_at_any_depth_is_reduced(self):
        for event in (
            {"type": "tool_use", "part": {"state": {"status": "error", "error": "words user_x"}}},
            {"type": "x", "properties": {"error": {"name": "Boom", "statusCode": "429",
             "data": {"responseBody": "user_x", "statusCode": 500}, "message": "user_x"}}},
            {"type": "error", "message": "user_x", "statusCode": 429},
            {"type": "error", "error": "plain user_x"},
            {"type": "step", "list": [{"error": {"message": "user_x", "cause": {"a": "user_x"}}}]},
        ):
            out = self.troubled(json.dumps(event))
            self.assertNotIn("user_x", out)
            self.assertNotIn("words", out)
        out = json.loads(
            self.troubled(
                json.dumps({"type": "x", "p": {"error": {"name": "Boom", "statusCode": "429",
                 "message": "m", "type": "bad type!"}}})
            )
        )
        self.assertEqual(out["p"]["error"], {"name": "Boom", "statusCode": 429})

    def test_the_runtimes_own_error_shape_keeps_its_status_and_none_of_its_words(self):
        event = {
            "type": "error",
            "error": {
                "name": "APIError",
                "data": {"message": "m user_x", "statusCode": 402, "responseBody": "user_x"},
            },
        }
        out = json.loads(self.troubled(json.dumps(event)))
        self.assertEqual(
            out, {"type": "error", "error": {"name": "APIError", "statusCode": 402}}
        )
        shaped = {"type": "x", "error": {"response": {"status": "429", "body": "user_x"}}}
        self.assertEqual(
            json.loads(self.troubled(json.dumps(shaped)))["error"], {"status": 429}
        )
        # The trouble is seen with numbers that look clean, and the stop words are plain.
        line = json.dumps(event)
        self.assertTrue(log_scrub.troubled("loose user_x\n" + line, clean=True))
        self.assertNotIn("user_x", log_scrub.scrub_log("loose user_x\n" + line, clean=True))
        clean = {"ok": 1, "client": 0, "server": 0, "last": 200, "last_model": None, "cause": None}
        self.assertEqual(
            log_scrub.stop_text("Done user_x\n" + line, clean),
            "the runtime stopped with an error",
        )

    def test_other_spellings_of_an_error_holder_are_reduced_the_same_way(self):
        for key in ("Error", "ERR", "err", "errors", "Errors"):
            event = {"type": "step", key: {"message": "user_x", "status": 500}}
            out = json.loads(self.troubled(json.dumps(event)))
            self.assertEqual(out[key], {"status": 500}, key)
        listed = {"type": "step", "errors": [{"message": "user_x", "statusCode": 402}, "user_x"]}
        out = self.troubled(json.dumps(listed))
        self.assertNotIn("user_x", out)
        self.assertEqual(json.loads(out)["errors"], [{"statusCode": 402}, {}])
        for kind in ("ERROR", "Error"):
            event = {"type": kind, "message": "user_x", "err": {"message": "user_x", "status": 402}}
            out = json.loads(log_scrub.scrub_log(json.dumps(event), clean=True))
            self.assertEqual(out, {"type": kind, "error": {"status": 402}})

    def test_a_kept_type_is_a_plain_word_or_event(self):
        for kind in ("x" * 65, "has space user_x", {"a": "user_x"}, ["user_x"], 5):
            event = {"type": kind, "error": {"message": "user_x", "status": 402}}
            out = log_scrub.scrub_log(json.dumps(event), clean=True)
            self.assertNotIn("user_x", out)
            self.assertEqual(json.loads(out)["type"], "event")

    def test_a_multi_line_error_dump_is_not_kept(self):
        out = self.troubled(
            "APICallError: Insufficient balance",
            "  statusCode: 402,",
            "  responseBody: '{\"user\":\"user_x\"}',",
        )
        self.assertEqual(out, "[3 lines of runtime text not kept]\n")

    def test_message_only_lines_and_a_body_before_the_status_are_not_kept(self):
        out = self.troubled(
            "AI_APICallError: Insufficient balance for user_x",
            "Error 402 Payment required for user_x",
            "user_x has no credit left (HTTP 402)",
        )
        self.assertNotIn("user_x", out)

    def test_a_cut_event_and_trailing_junk_are_handled(self):
        cut = '{"type":"error","error":{"type":"x","message":"user_x asked'
        junk = '{"type":"error","error":{"message":"user_x","status":402}} trailing user_x'
        out = log_scrub.scrub_log(cut + "\n" + junk, clean=True)
        self.assertNotIn("user_x", out)
        self.assertIn('"status":402', out)
        # A cut event is never kept, and it makes the log one with trouble.
        out = log_scrub.scrub_log("plain user_x\n" + cut, clean=True)
        self.assertNotIn("user_x", out)

    def test_an_event_behind_a_prefix_is_read_as_the_event(self):
        event = json.dumps(self.EVENT)
        for prefix in ("\ufeff", "\x1b[31m", "ERROR user_x: ", "\x1b[1;31mfailed\x1b[0m "):
            out = log_scrub.scrub_log(prefix + event, clean=True)
            self.assertNotIn("user_x", out)
            self.assertIn('"status":402', out)
            self.assertEqual(len(out.splitlines()), 1)

    def test_a_very_deep_line_does_not_crash_the_scrubber(self):
        deep = '{"a":' * 5000
        out = log_scrub.scrub_log(deep + "\nuser_x\n", clean=True)
        self.assertNotIn("user_x", out)
        nested = '{"error":' * 3000 + "1" + "}" * 3000
        self.assertNotIn("user_x", log_scrub.scrub_log(nested + " user_x", clean=True))

    def test_loose_text_is_kept_only_when_there_was_no_trouble(self):
        text = (
            "I looked around.\n"
            '{"type":"text","part":{"text":"Done {\\"files\\": [] }"}}\n'
            '{"type":"tool_use","error":null,"part":{"tool":"read"}}\n'
            "HTTP 429 Too Many Requests in a tool's output\n"
            "not {json at all\n"
            "\n"
        )
        self.assertEqual(log_scrub.scrub_log(text, clean=True), text)
        self.assertNotIn("Too Many", log_scrub.scrub_log(text, clean=False))
        # An error event anywhere makes the whole log one with trouble.
        mixed = text + json.dumps(self.EVENT) + "\n"
        out = log_scrub.scrub_log(mixed, clean=True)
        self.assertNotIn("Too Many", out)
        self.assertIn("lines of runtime text not kept", out)
        self.assertIn('{"type":"text"', out)  # events without an error stay

    def test_the_answers_record_says_whether_the_turn_was_clean(self):
        ok = {"ok": 3, "client": 0, "server": 0, "last": 200, "last_model": None, "cause": None}
        self.assertTrue(log_scrub.answers_clean(ok))
        for bad in (None, {**ok, "client": 1}, {**ok, "server": 1}, {**ok, "cause": "sign_in"}):
            self.assertFalse(log_scrub.answers_clean(bad))

    def test_the_words_about_a_stop_never_come_from_a_troubled_turn(self):
        line = "Error 402 Payment required for user_x"
        refused = {"ok": 0, "client": 1, "server": 0, "last": 402, "last_model": None, "cause": None}
        self.assertEqual(log_scrub.stop_text(line, refused), "the gateway answered HTTP 402")
        self.assertEqual(
            log_scrub.stop_text(line, None), "the runtime stopped with an error"
        )
        clean = {**refused, "client": 0, "last": 200}
        self.assertEqual(log_scrub.stop_text("one\nThe end.\n", clean), "The end.")
        # An error event in the log is trouble even when the numbers look clean.
        self.assertEqual(
            log_scrub.stop_text(json.dumps(self.EVENT) + "\nThe end.", clean),
            "the runtime stopped with an error",
        )
        for text in (line, json.dumps(self.EVENT)):
            self.assertNotIn("user_x", log_scrub.stop_text(text, refused))


class RealServerPreflightTests(unittest.TestCase):
    """`serve_check` against the real `keeplane knowledge serve`: no stand-in server."""

    def check(self, trimming, result_cache):
        import types

        options = types.SimpleNamespace(trimming=trimming, result_cache=result_cache)
        script = ROOT / "components/cli/keeplane.py"
        with TemporaryDirectory() as folder:
            folder = Path(folder)
            shutil.copytree(ROOT / "tests/fixtures/knowledge/sample", folder / "knowledge")
            shutil.copytree(ROOT / "tests/fixtures/knowledge/index-sample", folder / "index")
            (folder / "results").mkdir(mode=0o700)
            flags, extra = kb.tool_server_flags(options, folder, folder / "results")
            names = kb.serve_check(
                [sys.executable, str(script), "knowledge", "serve", "--knowledge",
                 str(folder / "knowledge"), "--index", str(folder / "index"), *flags],
                dict(os.environ), False, extra=extra)
        return flags, names

    def test_all_four_combinations_of_trimming_and_result_cache(self):
        for trimming, cache, extra in (
            ("off", "off", []),
            ("off", "on", []),  # refused as a run (see check_switches); the turn gets no tools
            ("on", "on", ["read", "recall", "search"]),
            ("on", "off", ["recall"]),
        ):
            flags, names = self.check(trimming, cache)
            self.assertEqual(sorted(names), sorted([*kb.KNOWLEDGE_TOOLS, *extra]), (trimming, cache))
            self.assertEqual("--no-tool-cache" in flags, trimming == "on" and cache == "off")

    def test_the_old_expectation_would_have_failed_for_trimming_on_cache_off(self):
        # What the preflight wrongly expected before: read and search with no tool cache.
        with TemporaryDirectory() as folder:
            folder = Path(folder)
            shutil.copytree(ROOT / "tests/fixtures/knowledge/sample", folder / "knowledge")
            shutil.copytree(ROOT / "tests/fixtures/knowledge/index-sample", folder / "index")
            (folder / "results").mkdir(mode=0o700)
            flags = ["--repo", str(folder), "--results", str(folder / "results"), "--no-tool-cache"]
            with self.assertRaises(kb.BacktestError):
                kb.serve_check(
                    [sys.executable, str(ROOT / "components/cli/keeplane.py"), "knowledge", "serve",
                     "--knowledge", str(folder / "knowledge"), "--index", str(folder / "index"), *flags],
                    dict(os.environ), False, extra=("recall", "read", "search"))


class KnowledgeLayersRowTests(unittest.TestCase):
    """The check reads the real `keeplane caching show` table, built by the code that prints it."""

    def table(self, project):
        from components.cli import caching_settings

        with TemporaryDirectory() as folder:
            if project is not None:
                (Path(folder) / ".keeplane").mkdir()
                (Path(folder) / ".keeplane/caching.json").write_text(json.dumps(project))
            return caching_settings.load(folder, "coding").table()

    def test_on_off_and_not_allowed(self):
        on = self.table(None)
        off = self.table({"version": 1, "use_cases": {"coding": {"knowledge_layers": False}}})
        no = self.table({"version": 1, "allow": {"knowledge_layers": False}})
        self.assertIn("knowledge layers", on)  # lower case, as printed
        self.assertFalse(kb.knowledge_layers_off(on))
        self.assertTrue(kb.knowledge_layers_off(off))
        self.assertTrue(kb.knowledge_layers_off(no))
        self.assertFalse(kb.knowledge_layers_off(""))


class PreflightUnitTests(unittest.TestCase):
    """The preflight's own steps, with stand-ins for the processes and the sandbox."""

    def runner(self, drop=False):
        import types

        options = types.SimpleNamespace(
            keeplane=["keeplane"], trimming="on", result_cache="off", repo=".")
        runner = kb.Runner.__new__(kb.Runner)
        runner.options, runner.knowledge, runner.index = options, "/k", "/i"
        runner.env, runner.drop, runner.profile = {}, drop, []
        return runner

    def preflight(self, runner, caching, calls=None):
        def process(command, *args, **kw):
            if "caching" in command:
                return caching
            return 0, "--knowledge --index", False

        def tools(refused, repo, results, cache_answers=True):
            if calls is not None:
                calls.append("tools")
            return types_ns(names=("recall",))

        types_ns = __import__("types").SimpleNamespace
        with unittest.mock.patch.object(kb, "run_process", process), \
                unittest.mock.patch.object(kb.result_tools, "Tools", tools), \
                unittest.mock.patch.object(kb, "hand_over", lambda *a: calls is None or calls.append("hand_over")), \
                unittest.mock.patch.object(kb, "serve_check", lambda *a, **k: ["kb_locate", "recall"]), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            runner.preflight()
        return printed.getvalue()

    def test_the_names_are_worked_out_before_the_folder_is_handed_over(self):
        calls = []
        self.preflight(self.runner(drop=True), (0, "knowledge layers   yes   on   default", False), calls)
        self.assertEqual(calls, ["tools", "hand_over"])

    def test_a_readable_off_setting_refuses(self):
        row = "knowledge layers              yes           off    project file"
        with self.assertRaises(kb.BacktestError) as raised:
            self.preflight(self.runner(), (0, row, False))
        self.assertIn("knowledge_layers", str(raised.exception))

    def test_an_unreadable_setting_prints_one_line_and_goes_on(self):
        for caching in ((1, "", False), (None, "", True)):
            printed = self.preflight(self.runner(), caching)
            self.assertEqual(printed.count(kb.LAYERS_UNREADABLE), 1)
        printed = self.preflight(self.runner(), (0, "knowledge layers   yes   on   default", False))
        self.assertNotIn(kb.LAYERS_UNREADABLE, printed)
