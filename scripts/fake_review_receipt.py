#!/usr/bin/env python3
"""Separate fake Student Track consumer: write only isolated synthetic receipts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

CODES = [
    "unsupported_contract",
    "invalid_package",
    "hash_mismatch",
    "package_conflict",
    "evidence_mismatch",
    "service_unavailable",
    "internal_error",
]


def write_receipt(
    root: Path, package_id: str, status: str, outcome: str | None, code: str | None
) -> dict:
    if not root.is_absolute():
        raise ValueError("data root must be absolute")
    root = root.resolve(strict=True)
    metadata = json.loads((root / "synthetic-review-demo.json").read_text(encoding="utf-8"))
    if (
        metadata.get("format") != "wcg.synthetic-review-demo.v1"
        or metadata.get("sourceId") != "synthetic-review"
        or metadata.get("segmentIds") != ["synthetic-segment-a", "synthetic-segment-b"]
        or package_id not in metadata["segmentIds"]
    ):
        raise ValueError("only prepared synthetic packages are permitted")
    if status == "accepted":
        if outcome not in {"pending_review", "no_value"} or code is not None:
            raise ValueError("accepted requires an outcome and no code")
    elif status in {"retryable_failure", "rejected"}:
        if outcome is not None or code not in CODES:
            raise ValueError("failure requires a code and no outcome")
    else:
        raise ValueError("unsupported receipt status")
    package_path = (
        root / "student-track-exchange/v1/packages/synthetic-review" / f"{package_id}.json"
    )
    marker_path = package_path.with_suffix(".sha256")
    if any(root not in path.resolve(strict=True).parents for path in (package_path, marker_path)):
        raise ValueError("package escaped demo root")
    raw = package_path.read_bytes()
    package = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    if (
        marker_path.read_text(encoding="ascii").strip() != digest
        or package.get("contractVersion") != "wcc.student-track-file.v1"
        or package.get("packageId") != package_id
        or package.get("source", {}).get("id") != "synthetic-review"
    ):
        raise ValueError("package identity or completion marker is invalid")
    receipt_id = f"synthetic-receipt-{uuid.uuid4().hex}"
    receipt = {
        "contractVersion": "student-track.wecom-receipt.v1",
        "receiptId": receipt_id,
        "packageId": package_id,
        "packageSha256": digest,
        "processedAt": datetime.now(timezone.utc).isoformat(),
        "consumerVersion": "synthetic-fake-st-v1",
        "status": status,
    }
    if outcome is not None:
        receipt["outcome"] = outcome
    if code is not None:
        receipt["code"] = code
    directory = root / "student-track-exchange/v1/receipts/synthetic-review" / package_id
    if root not in directory.resolve().parents:
        raise ValueError("receipt directory escaped demo root")
    directory.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".synthetic-receipt-", dir=directory)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(receipt, handle, ensure_ascii=False)
            handle.write("\n")
        os.replace(temporary, directory / f"{receipt_id}.json")
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return {"packageId": package_id, "status": status, "receiptId": receipt_id}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--package-id", required=True)
    parser.add_argument(
        "--status", choices=["accepted", "retryable_failure", "rejected"], required=True
    )
    parser.add_argument("--outcome", choices=["pending_review", "no_value"])
    parser.add_argument("--code", choices=CODES)
    args = parser.parse_args()
    try:
        result = write_receipt(
            args.data_root, args.package_id, args.status, args.outcome, args.code
        )
        print(json.dumps(result))
    except (ValueError, KeyError, TypeError, OSError):
        print(
            "Fake receipt refused: use a prepared synthetic package and valid outcome.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
