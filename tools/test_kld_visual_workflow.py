#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Static workflow checks for persistent KLD visual dedup history."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DAILY = ROOT / ".github" / "workflows" / "daily_post_klg.yml"
SAFE_TEST = ROOT / ".github" / "workflows" / "safe_test_post.yml"
IMAGE_FIRST = ROOT / "kld_image_first.py"
IMAGE_TOOL = ROOT / "tools" / "kld_visual_fixture_image.py"
DELIVERY_RESTORE = ROOT / ".github" / "scripts" / "restore_kld_delivery_snapshot.py"


def _read(path: Path) -> str:
    return path.read_text("utf-8")


def _assert(name: str, condition: bool, detail: str = "") -> None:
    if not condition:
        raise AssertionError(f"{name}: {detail or 'assertion failed'}")


def _block(text: str, start: str, end: str | None = None) -> str:
    start_idx = text.index(start)
    end_idx = text.index(end, start_idx) if end else len(text)
    return text[start_idx:end_idx]


def _load_delivery_restore_module():
    spec = importlib.util.spec_from_file_location("kld_delivery_restore_under_test", DELIVERY_RESTORE)
    if spec is None or spec.loader is None:
        raise AssertionError("unable to load KLD delivery restore module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _assert_approved_daily_schedule(workflow: str) -> None:
    """Keep all scheduled triggers and their job routing consistent with KLD local time."""
    approved = (
        ("morning", "50 4 * * *", "evening"),
        ("evening", "50 13 * * *", "noon_fx"),
        ("noon_fx", "50 9 * * *", None),
    )
    _assert("exactly_three_local_crons", len(re.findall(r"(?m)^    - cron:", workflow)) == len(approved))
    for job, cron, next_job in approved:
        key = f"    - cron: '{cron}'\n      timezone: 'Europe/Kaliningrad'"
        _assert(f"{job}_approved_local_cron", workflow.count(key) == 1)
        block = workflow.split(f"\n  {job}:\n", 1)
        _assert(f"{job}_exists", len(block) == 2)
        section = block[1]
        if next_job is not None:
            next_block = section.split(f"\n  {next_job}:\n", 1)
            _assert(f"{job}_boundary", len(next_block) == 2)
            section = next_block[0]
        trigger = f"github.event.schedule == '{cron}'"
        _assert(f"{job}_matching_trigger", trigger in section)
        _assert(f"{job}_unique_trigger", workflow.count(trigger) == 1)


def test_daily_visual_history_cache() -> None:
    text = _read(DAILY)
    _assert("daily_cache_action", "uses: actions/cache@v4" in text)
    _assert("daily_prod_path", "path: .cache/kld_visual_history_prod.json" in text)
    _assert("daily_test_path", "path: .cache/kld_visual_history_test.json" in text)
    _assert(
        "daily_prod_unique_key",
        "key: kld-visual-history-prod-${{ github.run_id }}-${{ github.run_attempt }}-${{ github.job }}" in text,
    )
    _assert(
        "daily_test_unique_key",
        "key: kld-visual-history-test-${{ github.run_id }}-${{ github.run_attempt }}-${{ github.job }}" in text,
    )
    _assert("daily_prod_prefix", "kld-visual-history-prod-" in text)
    _assert("daily_test_prefix", "kld-visual-history-test-" in text)
    _assert("daily_namespace_arg", "--history-namespace\", history_namespace" in text)
    _assert_approved_daily_schedule(text)
    print("PASS daily_visual_history_cache")



def test_production_delivery_idempotency_persistence_contract() -> None:
    text = _read(DAILY)
    helper = _read(IMAGE_FIRST)
    restore = _read(DELIVERY_RESTORE)
    compile(restore, str(DELIVERY_RESTORE), "exec")

    _assert("stable_workflow_concurrency", "group: daily-post-kld\n  cancel-in-progress: false" in text)
    _assert("actions_read_permission", "actions: read" in text)
    _assert("delivery_env", 'KLD_DELIVERY_DIR: ".cache/kld_delivery"' in text)
    _assert("delivery_cache", "kld-delivery-" in text)
    _assert("delivery_restore_twice", text.count("restore_kld_delivery_snapshot.py") == 2)
    _assert("delivery_snapshot_twice", text.count("Upload KLD delivery snapshot") == 2)
    _assert("workflow_dispatch_preserved", "workflow_dispatch:" in text)
    _assert_approved_daily_schedule(text)
    _assert("production_contract_both_jobs", text.count("production=production_delivery") == 2)
    _assert("delivery_dir_both_jobs", text.count('delivery_dir=os.getenv("KLD_DELIVERY_DIR", ".cache/kld_delivery")') == 2)
    _assert("production_forces_guarded_path", text.count("format_v2 = production_requested or") == 2)

    _assert("receipt_authority", "def load_kld_delivery_receipt(" in helper)
    _assert("complete_receipt_noop", "skipped_delivery_receipt_complete" in helper)
    _assert("image_phase_guard", "KLD_IMAGE_SEND_SKIP_RECEIPT_EXISTS" in helper)
    _assert("text_phase_guard", "KLD_TEXT_SEND_SKIP_RECEIPT_EXISTS" in helper)
    _assert("image_result_not_authority", "delivery_receipt_path" in helper and "result_path" in helper)

    _assert("snapshot_prefix", 'SNAPSHOT_PREFIX = "kld-delivery-snapshot-"' in restore)
    _assert("snapshot_validates_image_and_text", "image_delivered" in restore and "text_delivered" in restore)
    print("PASS production_delivery_idempotency_persistence_contract")

def test_delivery_snapshot_transient_api_retry_is_bounded_and_fail_closed() -> None:
    module = _load_delivery_restore_module()
    calls: list[str] = []
    sleeps: list[float] = []

    def transient_then_success(command, *, text, stderr):
        calls.append(command[-1])
        if len(calls) < 3:
            raise module.subprocess.CalledProcessError(
                1,
                command,
                stderr="gh: Server Error (HTTP 502)",
            )
        return '{"artifacts": []}'

    module.subprocess.check_output = transient_then_success
    module.time.sleep = lambda delay: sleeps.append(delay)
    payload = module._gh_json("repos/example/repo/actions/artifacts?per_page=100")
    _assert("delivery_restore_retry_success", payload == {"artifacts": []}, str(payload))
    _assert("delivery_restore_retry_attempts", len(calls) == 3, str(calls))
    _assert("delivery_restore_retry_backoff", sleeps == [1.0, 2.0], str(sleeps))

    calls.clear()
    sleeps.clear()

    def non_transient(command, *, text, stderr):
        calls.append(command[-1])
        raise module.subprocess.CalledProcessError(
            1,
            command,
            stderr="gh: HTTP 401: Bad credentials",
        )

    module.subprocess.check_output = non_transient
    try:
        module._gh_json("repos/example/repo/actions/artifacts?per_page=100")
    except module.subprocess.CalledProcessError:
        pass
    else:
        raise AssertionError("non-transient GitHub API error must fail immediately")
    _assert("delivery_restore_nontransient_once", len(calls) == 1, str(calls))
    _assert("delivery_restore_nontransient_no_sleep", sleeps == [], str(sleeps))

    calls.clear()
    sleeps.clear()

    def exhausted_transient(command, *, text, stderr):
        calls.append(command[-1])
        raise module.subprocess.CalledProcessError(
            1,
            command,
            stderr="gh: Server Error (HTTP 503)",
        )

    module.subprocess.check_output = exhausted_transient
    try:
        module._gh_json("repos/example/repo/actions/artifacts?per_page=100")
    except module.subprocess.CalledProcessError:
        pass
    else:
        raise AssertionError("exhausted transient GitHub API errors must remain fail-closed")
    _assert("delivery_restore_exhaustion_attempts", len(calls) == 3, str(calls))
    _assert("delivery_restore_exhaustion_backoff", sleeps == [1.0, 2.0], str(sleeps))
    print("PASS delivery_snapshot_transient_api_retry_is_bounded_and_fail_closed")


def test_safe_test_visual_history_cache_and_checkbox() -> None:
    text = _read(SAFE_TEST)
    generic_cache = _block(text, "      - name: Restore .cache", "      - name: Restore KLD visual history (prod)")
    _assert("safe_generic_cache_keeps_cache_dir", "path: |\n            .cache" in generic_cache)
    _assert(
        "safe_generic_cache_excludes_prod_visual_history",
        "!.cache/kld_visual_history_prod.json" in generic_cache,
    )
    _assert(
        "safe_generic_cache_excludes_test_visual_history",
        "!.cache/kld_visual_history_test.json" in generic_cache,
    )
    _assert("safe_prod_path", "path: .cache/kld_visual_history_prod.json" in text)
    _assert("safe_test_path", "path: .cache/kld_visual_history_test.json" in text)
    _assert(
        "safe_test_unique_key",
        "key: kld-visual-history-test-${{ github.run_id }}-${{ github.run_attempt }}-${{ github.job }}" in text,
    )
    _assert("safe_test_prefix", "kld-visual-history-test-" in text)
    _assert("safe_checkbox_declared", "send_image_to_test:" in text)
    _assert("safe_checkbox_invokes_tool", "python tools/kld_visual_fixture_image.py" in text)
    _assert("safe_tool_uses_test_namespace", "--history-namespace test" in text)
    _assert(
        "safe_history_restore_before_image_generation",
        text.index("      - name: Restore KLD visual history (test)") < text.index("python tools/kld_visual_fixture_image.py"),
    )
    _assert("safe_inline_imagegen_removed", "import imagegen" not in text)
    print("PASS safe_test_visual_history_cache_and_checkbox")


def test_evening_waits_for_morning_without_losing_dispatch_paths() -> None:
    text = _read(DAILY)
    evening = _block(text, "  evening:", "  noon_fx:")
    _assert("evening_needs_morning", "needs: morning" in evening)
    _assert("evening_always_condition", "always() &&" in evening)
    _assert("evening_schedule_still_allowed", "github.event.schedule == '50 13 * * *'" in evening)
    _assert("evening_manual_still_allowed", "github.event.inputs.run_evening" in evening)
    _assert("evening_no_morning_gate", "github.event.inputs.run_morning" not in evening)
    print("PASS evening_waits_for_morning_without_losing_dispatch_paths")


def test_image_first_visibility_sidecar_wiring() -> None:
    text = _read(DAILY)
    morning = _block(text, "  morning:", "  evening:")
    evening = _block(text, "  evening:", "  noon_fx:")
    sidecar_out = '"--visibility-context-out", "format_v2_visibility_context.json"'
    sidecar_in = '"--visibility-context-file", "format_v2_visibility_context.json"'

    _assert("sidecar_out_both_jobs", text.count(sidecar_out) == 2)
    _assert("sidecar_in_both_jobs", text.count(sidecar_in) == 2)
    for name, block in (("morning", morning), ("evening", evening)):
        _assert(f"{name}_preview_writes_sidecar", sidecar_out in block)
        _assert(f"{name}_image_reads_sidecar", sidecar_in in block)
        _assert(
            f"{name}_sidecar_written_before_image",
            block.index(sidecar_out) < block.index(sidecar_in),
        )
        _assert(f"{name}_shared_orchestrator", "run_image_first_publication(" in block)
        _assert(f"{name}_text_callback", "send_text=lambda text_path:" in block)
    print("PASS image_first_visibility_sidecar_wiring")


def test_image_failure_is_nonblocking_and_diagnostics_are_always_uploaded() -> None:
    text = _read(DAILY)
    helper = _read(IMAGE_FIRST)
    image_tool = _read(IMAGE_TOOL)
    morning = _block(text, "  morning:", "  evening:")
    evening = _block(text, "  evening:", "  noon_fx:")

    _assert("no_image_check_true", "subprocess.run(img_cmd, check=True)" not in text)
    _assert("shared_orchestrator_twice", text.count("run_image_first_publication(") == 2)
    _assert("helper_runs_image_before_text", helper.index("run_process(list(image_cmd))") < helper.index("send_text(str(message_path))"))
    _assert("helper_warns_and_continues", "KLD image unavailable; text publication continued" in helper)
    _assert("text_failure_reraised", "text_error_type" in helper and "raise\n" in helper)
    _assert("expected_duplicate_not_system_exit", "only exact duplicate candidates; refusing to send" not in image_tool)
    _assert("structured_result", '"fallback_sent"' in image_tool and '"failed_nonfatal"' in image_tool)
    for field in (
        '"http_attempt_count"',
        '"selected_scene_family"',
        '"selected_composition"',
        '"selected_cache_key"',
        '"dedup_reason"',
        '"dedup_distance"',
        '"local_cover_published"',
        '"cover_validation"',
    ):
        _assert(f"structured_diagnostics_{field}", field in image_tool)
    _assert("stable_horde_second_backend", "generate_kld_stable_horde_image" in image_tool)
    _assert("semantic_cover_gate", "validate_kld_cover_semantics" in image_tool)
    _assert("near_duplicate_not_promoted", "least_similar" not in image_tool)

    for name, block in (("morning", morning), ("evening", evening)):
        _assert(f"{name}_artifact_always", "if: always()" in block)
        _assert(f"{name}_artifact_action", "uses: actions/upload-artifact@v4" in block)
        for artifact in (
            "image_result.json",
            "image_prompt_metadata.json",
            "safe_test_post_preview.log",
            "format_v2_message.txt",
            "format_v2_visibility_context.json",
        ):
            _assert(f"{name}_artifact_{artifact}", artifact in block)
        _assert(f"{name}_no_secret_env_artifact", "env:" not in _block(block, "publication diagnostics"))
    print("PASS image_failure_is_nonblocking_and_diagnostics_are_always_uploaded")


def test_simulated_manual_morning_evening_history_chain() -> None:
    cache_store: dict[str, list[str]] = {}
    prefix = "kld-visual-history-prod-"
    run_id = "12345"
    run_attempt = "1"

    def restore(primary_key: str) -> list[str]:
        if primary_key in cache_store:
            return list(cache_store[primary_key])
        candidates = [(key, value) for key, value in cache_store.items() if key.startswith(prefix)]
        if not candidates:
            return []
        key, value = candidates[-1]
        _assert("sim_restore_prefix_key", key.startswith(prefix), key)
        return list(value)

    def save(primary_key: str, value: list[str]) -> None:
        cache_store[primary_key] = list(value)

    morning_key = f"{prefix}{run_id}-{run_attempt}-morning"
    evening_key = f"{prefix}{run_id}-{run_attempt}-evening"
    morning_history = restore(morning_key)
    morning_history.append("A")
    save(morning_key, morning_history)

    evening_history = restore(evening_key)
    _assert("sim_evening_restores_morning_entry", evening_history == ["A"], evening_history)
    evening_history.append("B")
    save(evening_key, evening_history)

    final_history = restore(evening_key)
    _assert("sim_final_history_has_both_entries", final_history == ["A", "B"], final_history)
    print("PASS simulated_manual_morning_evening_history_chain")


def test_pillow_is_bounded_dependency() -> None:
    requirements = (ROOT / "requirements.txt").read_text("utf-8")
    _assert("pillow_bound", "Pillow>=10,<12" in requirements)
    print("PASS pillow_is_bounded_dependency")


TESTS = [
    test_daily_visual_history_cache,
    test_production_delivery_idempotency_persistence_contract,
    test_delivery_snapshot_transient_api_retry_is_bounded_and_fail_closed,
    test_safe_test_visual_history_cache_and_checkbox,
    test_evening_waits_for_morning_without_losing_dispatch_paths,
    test_image_first_visibility_sidecar_wiring,
    test_image_failure_is_nonblocking_and_diagnostics_are_always_uploaded,
    test_simulated_manual_morning_evening_history_chain,
    test_pillow_is_bounded_dependency,
]


def main() -> None:
    for test in TESTS:
        test()
    print(f"OK: {len(TESTS)} KLD visual workflow checks passed")


if __name__ == "__main__":
    main()
