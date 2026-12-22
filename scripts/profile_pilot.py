"""Local, zero-PII pilot dataset profiling script for ResQFlow AI.

Reads ``ndr_events.jsonl`` and ``sample_conversations.jsonl`` line by line,
computes aggregate statistics only, and never prints or stores customer PII,
raw messages, phone numbers, addresses, or shipment identifiers.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

MAX_CATEGORY_LEN = 64
CUSTOMER_ROLES = {"customer", "user", "buyer", "recipient"}


def _first_present(record: dict[str, Any], keys: tuple[str, ...]) -> Any:
    """Return the first non-empty value found for any candidate key."""
    for key in keys:
        value = record.get(key)
        if value is not None and value != "":
            return value
    return None


def _safe_category(value: Any) -> str | None:
    """Normalize a bounded categorical value without risking PII leakage."""
    if value is None or value == "":
        return None
    if isinstance(value, (dict, list)):
        return "invalid_type"
    text = str(value).strip()
    if not text:
        return None
    if len(text) > MAX_CATEGORY_LEN:
        return "oversized_value"
    return text


def _count_customer_turns(record: dict[str, Any]) -> int:
    """Count customer message turns without reading or storing message content."""
    explicit_turns = record.get("customer_turns")
    if isinstance(explicit_turns, list):
        return len(explicit_turns)
    if isinstance(explicit_turns, int) and explicit_turns >= 0:
        return explicit_turns

    messages = _first_present(record, ("messages", "turns", "conversation"))
    if isinstance(messages, list):
        count = 0
        for item in messages:
            if not isinstance(item, dict):
                continue
            role = str(
                _first_present(item, ("role", "sender", "speaker", "author")) or ""
            ).strip().lower()
            if role in CUSTOMER_ROLES:
                count += 1
        return count

    return 0


def _extract_gold_action_and_fields(record: dict[str, Any]) -> tuple[str | None, list[str]]:
    """Extract only the gold action label and gold field key names (never values)."""
    gold_obj = record.get("gold")
    action_raw = _first_present(record, ("gold_action", "expected_action", "action"))
    if action_raw is None and isinstance(gold_obj, dict):
        action_raw = _first_present(gold_obj, ("action", "gold_action", "expected_action"))

    action = _safe_category(action_raw)

    field_names: list[str] = []
    fields_container = _first_present(
        record, ("gold_fields", "gold_params", "gold_arguments", "gold_payload")
    )
    if isinstance(fields_container, dict):
        field_names = [str(k) for k in fields_container.keys()]
    elif isinstance(gold_obj, dict):
        excluded = {"action", "gold_action", "expected_action"}
        nested = _first_present(gold_obj, ("fields", "params", "arguments", "payload"))
        if isinstance(nested, dict):
            field_names = [str(k) for k in nested.keys()]
        else:
            field_names = [str(k) for k in gold_obj.keys() if str(k) not in excluded]

    return action, sorted(set(field_names))


def profile_ndr_events(jsonl_path: Path) -> dict[str, Any]:
    """Stream ndr_events.jsonl line by line and compute aggregate NDR metrics."""
    total_records = 0
    valid_records = 0
    invalid_json_rows = 0
    missing_language_count = 0
    duplicate_ndr_id_count = 0
    duplicate_awb_count = 0

    reason_counts: Counter[str] = Counter()
    language_counts: Counter[str] = Counter()
    payment_counts: Counter[str] = Counter()
    attempt_counts: Counter[str] = Counter()

    # Track identifiers only in transient local sets to count duplicates; never emit them.
    seen_ndr_ids: set[str] = set()
    seen_awbs: set[str] = set()

    with jsonl_path.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            total_records += 1
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                invalid_json_rows += 1
                continue

            if not isinstance(row, dict):
                invalid_json_rows += 1
                continue

            valid_records += 1

            reason = _safe_category(
                _first_present(row, ("reason_code", "ndr_reason", "failure_reason"))
            )
            reason_counts[reason or "missing"] += 1

            customer_block = row.get("customer") if isinstance(row.get("customer"), dict) else {}
            language = _safe_category(
                _first_present(row, ("preferred_language", "language", "lang"))
                or _first_present(customer_block, ("preferred_language", "language", "lang"))
            )
            if language is None:
                missing_language_count += 1
            else:
                language_counts[language] += 1

            payment_mode = _safe_category(
                _first_present(row, ("payment_mode", "payment_type"))
            )
            payment_counts[payment_mode or "missing"] += 1

            attempt = _safe_category(
                _first_present(row, ("attempt_number", "attempt_no", "attempt", "delivery_attempt"))
            )
            attempt_counts[attempt or "missing"] += 1

            ndr_id = _first_present(row, ("ndr_id", "event_id", "id"))
            if ndr_id is not None:
                ndr_key = str(ndr_id).strip()
                if ndr_key:
                    if ndr_key in seen_ndr_ids:
                        duplicate_ndr_id_count += 1
                    else:
                        seen_ndr_ids.add(ndr_key)

            awb = _first_present(row, ("awb", "awb_number", "tracking_id"))
            if awb is not None:
                awb_key = str(awb).strip()
                if awb_key:
                    if awb_key in seen_awbs:
                        duplicate_awb_count += 1
                    else:
                        seen_awbs.add(awb_key)

    return {
        "total_records": total_records,
        "valid_records": valid_records,
        "invalid_json_rows": invalid_json_rows,
        "reason_code_distribution": dict(sorted(reason_counts.items())),
        "preferred_language_distribution": dict(sorted(language_counts.items())),
        "missing_language_count": missing_language_count,
        "payment_mode_distribution": dict(sorted(payment_counts.items())),
        "attempt_number_distribution": dict(sorted(attempt_counts.items())),
        "duplicate_ndr_id_count": duplicate_ndr_id_count,
        "duplicate_awb_count": duplicate_awb_count,
    }


def profile_sample_conversations(jsonl_path: Path) -> dict[str, Any]:
    """Stream sample_conversations.jsonl line by line and compute aggregate metrics."""
    total_conversations = 0
    valid_conversations = 0
    invalid_json_rows = 0
    no_reply_conversation_count = 0
    missing_gold_label_count = 0
    total_customer_turns = 0
    max_customer_turns = 0

    language_counts: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()
    gold_action_counts: Counter[str] = Counter()
    gold_fields_by_action: dict[str, set[str]] = {}

    with jsonl_path.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            total_conversations += 1
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                invalid_json_rows += 1
                continue

            if not isinstance(row, dict):
                invalid_json_rows += 1
                continue

            valid_conversations += 1

            language = _safe_category(
                _first_present(row, ("language", "preferred_language", "lang"))
            )
            language_counts[language or "missing"] += 1

            reason = _safe_category(
                _first_present(row, ("reason_code", "ndr_reason", "failure_reason"))
            )
            reason_counts[reason or "missing"] += 1

            turns = _count_customer_turns(row)
            total_customer_turns += turns
            if turns == 0:
                no_reply_conversation_count += 1
            if turns > max_customer_turns:
                max_customer_turns = turns

            gold_action, gold_fields = _extract_gold_action_and_fields(row)
            if gold_action is None:
                missing_gold_label_count += 1
            else:
                gold_action_counts[gold_action] += 1
                gold_fields_by_action.setdefault(gold_action, set()).update(gold_fields)

    average_turns = (
        round(total_customer_turns / valid_conversations, 2)
        if valid_conversations > 0
        else 0.0
    )

    return {
        "total_conversations": total_conversations,
        "valid_conversations": valid_conversations,
        "invalid_json_rows": invalid_json_rows,
        "language_distribution": dict(sorted(language_counts.items())),
        "reason_code_distribution": dict(sorted(reason_counts.items())),
        "gold_action_distribution": dict(sorted(gold_action_counts.items())),
        "no_reply_conversation_count": no_reply_conversation_count,
        "average_customer_turns": average_turns,
        "max_customer_turns": max_customer_turns,
        "missing_gold_label_count": missing_gold_label_count,
        "gold_field_names_by_action": {
            action: sorted(fields)
            for action, fields in sorted(gold_fields_by_action.items())
        },
    }


def profile_directory(pilot_dir: Path) -> dict[str, Any]:
    """Profile ndr_events.jsonl and sample_conversations.jsonl in pilot_dir."""
    ndr_path = pilot_dir / "ndr_events.jsonl"
    conv_path = pilot_dir / "sample_conversations.jsonl"

    if not ndr_path.is_file():
        raise FileNotFoundError(f"Missing required file: {ndr_path.name}")
    if not conv_path.is_file():
        raise FileNotFoundError(f"Missing required file: {conv_path.name}")

    return {
        "ndr_events": profile_ndr_events(ndr_path),
        "sample_conversations": profile_sample_conversations(conv_path),
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for local pilot dataset profiling."""
    parser = argparse.ArgumentParser(
        description="Compute non-PII aggregate statistics for ResQFlow AI pilot JSONL files."
    )
    parser.add_argument(
        "pilot_dir",
        type=Path,
        help="Path to local directory containing ndr_events.jsonl and sample_conversations.jsonl.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to save aggregated JSON summary (e.g., docs/dataset_profile.json).",
    )
    parser.add_argument(
        "--save",
        action="store_true",
        help="Save aggregated JSON summary to docs/dataset_profile.json.",
    )
    args = parser.parse_args(argv)

    if not args.pilot_dir.is_dir():
        print(f"Error: Directory not found: {args.pilot_dir}", file=sys.stderr)
        return 1

    try:
        summary = profile_directory(args.pilot_dir)
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    rendered = json.dumps(summary, indent=2, ensure_ascii=False)
    print(rendered)

    output_path = args.output
    if output_path is None and args.save:
        output_path = Path("docs") / "dataset_profile.json"

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(rendered + "\n", encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
