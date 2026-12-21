"""Synthetic non-PII verification tests for scripts/profile_pilot.py."""

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "profile_pilot.py"


def test_profile_pilot_synthetic_non_pii(tmp_path: Path) -> None:
    """Verify aggregate counts, malformed row handling, and zero PII leakage."""
    ndr_file = tmp_path / "ndr_events.jsonl"
    conv_file = tmp_path / "sample_conversations.jsonl"
    output_file = tmp_path / "dataset_profile.json"

    ndr_lines = [
        json.dumps(
            {
                "ndr_id": "NDR-001",
                "awb": "FAKEAWB123456",
                "reason_code": "CUSTOMER_UNAVAILABLE",
                "preferred_language": "hi",
                "payment_mode": "COD",
                "attempt_number": 1,
                "customer_name": "Test Customer",
                "phone": "9876543210",
                "address": "MG Road, Bengaluru",
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "ndr_id": "NDR-002",
                "awb": "FAKEAWB123456",
                "reason_code": "ADDRESS_INCOMPLETE",
                "preferred_language": "ta",
                "payment_mode": "COD",
                "attempt_number": 2,
                "phone": "9876543210",
                "address": "MG Road, Bengaluru",
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "ndr_id": "NDR-003",
                "awb": "FAKEAWB789012",
                "reason_code": "CUSTOMER_UNAVAILABLE",
                "payment_mode": "COD",
                "attempt_number": 1,
            },
            ensure_ascii=False,
        ),
        "{broken-json-row",
    ]
    ndr_file.write_text("\n".join(ndr_lines) + "\n", encoding="utf-8")

    conv_lines = [
        json.dumps(
            {
                "awb": "FAKEAWB123456",
                "language": "hi",
                "reason_code": "CUSTOMER_UNAVAILABLE",
                "messages": [
                    {"role": "assistant", "text": "नमस्ते, क्या आप कल डिलीवरी चाहेंगे?"},
                    {"role": "customer", "text": "नमस्ते, कल सुबह MG Road पर भेज दें, फोन 9876543210"},
                    {"role": "customer", "text": "सुबह का समय ठीक है"},
                ],
                "gold_action": "reschedule",
                "gold_fields": {"reattempt_date": "2026-12-22", "slot": "morning"},
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "awb": "FAKEAWB999000",
                "language": "ta",
                "reason_code": "ADDRESS_INCOMPLETE",
                "messages": [
                    {"role": "assistant", "text": "வணக்கம்"},
                    {"role": "customer", "text": "நாளை காலை MG Road முகவரிக்கு அனுப்பவும்"},
                ],
                "gold_action": "update_address",
                "gold_fields": {"landmark": "Near Gate", "pincode": "600001"},
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "awb": "FAKEAWB789012",
                "language": "en",
                "reason_code": "CUSTOMER_UNAVAILABLE",
                "messages": [
                    {"role": "assistant", "text": "Hello, please reply to confirm."},
                ],
            },
            ensure_ascii=False,
        ),
        "{malformed-conversation-json",
    ]
    conv_file.write_text("\n".join(conv_lines) + "\n", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), str(tmp_path), "--output", str(output_file)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert output_file.is_file()

    saved_text = output_file.read_text(encoding="utf-8")
    summary = json.loads(saved_text)

    ndr = summary["ndr_events"]
    assert ndr["total_records"] == 4
    assert ndr["valid_records"] == 3
    assert ndr["invalid_json_rows"] == 1
    assert ndr["missing_language_count"] == 1
    assert ndr["duplicate_awb_count"] == 1
    assert ndr["duplicate_ndr_id_count"] == 0
    assert ndr["preferred_language_distribution"] == {"hi": 1, "ta": 1}

    conv = summary["sample_conversations"]
    assert conv["total_conversations"] == 4
    assert conv["valid_conversations"] == 3
    assert conv["invalid_json_rows"] == 1
    assert conv["no_reply_conversation_count"] == 1
    assert conv["max_customer_turns"] == 2
    assert conv["average_customer_turns"] == 1.0
    assert conv["missing_gold_label_count"] == 1
    assert conv["gold_field_names_by_action"] == {
        "reschedule": ["reattempt_date", "slot"],
        "update_address": ["landmark", "pincode"],
    }

    forbidden_strings = [
        "9876543210",
        "MG Road",
        "Test Customer",
        "FAKEAWB123456",
        "FAKEAWB789012",
        "FAKEAWB999000",
        "NDR-001",
        "नमस्ते",
        "நாளை",
        "Near Gate",
    ]
    combined_output = result.stdout + "\n" + saved_text
    for secret in forbidden_strings:
        assert secret not in combined_output
