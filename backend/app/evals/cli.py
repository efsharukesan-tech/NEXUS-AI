"""CLI release-gate runner for the deterministic Eval Harness (Phase 7 Step 5).

Run from the backend folder:
    python -m app.evals.cli --label pre-prompt-change

By default this uses a throwaway temporary SQLite database so the real
`database/nexus.db` is never mutated. Pass `--database-url` explicitly to write
the eval run into a specific database.

Exit codes:
    0  release gate PASSED
    1  release gate BLOCKED / failed (or runtime error)
    2  invalid CLI arguments / unreadable overrides file
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.eval import EvalCaseResult, EvalRun  # noqa: F401 (register tables)
from app.services import eval_service as svc


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.evals.cli",
        description="Run the deterministic NEXUS AI golden eval suite and enforce the release gate.",
    )
    parser.add_argument("--label", default="cli", help="Human-readable label stored on the eval run.")
    parser.add_argument("--category", default=None, help="Only run cases in this category.")
    parser.add_argument("--tag", default=None, help="Only run cases carrying this tag.")
    parser.add_argument("--suite-name", default="golden", help="Suite name stored on the eval run.")
    parser.add_argument("--source", default="golden", choices=("golden", "replay", "mixed"))
    parser.add_argument("--min-pass-rate", type=float, default=svc.DEFAULT_MIN_PASS_RATE)
    parser.add_argument("--max-tool-error-rate", type=float, default=svc.DEFAULT_MAX_TOOL_ERROR_RATE)
    parser.add_argument(
        "--database-url",
        default=None,
        help="Explicit SQLAlchemy database URL. Default: throwaway temporary SQLite DB.",
    )
    parser.add_argument(
        "--trace-overrides",
        default=None,
        help="Optional path to a JSON object {case_id: trace_override} for forced-failure drills.",
    )
    return parser


def _load_overrides(path: Optional[str]) -> Optional[Dict[str, Any]]:
    if not path:
        return None
    target = Path(path)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Cannot read trace overrides file '{target}': {exc}") from None
    if not isinstance(data, dict):
        raise ValueError("Trace overrides JSON must be an object keyed by case id.")
    return data


def _print_summary(detail: Dict[str, Any]) -> None:
    gate = "PASS" if detail.get("gate_passed") else "BLOCKED"
    print("NEXUS AI - Golden Eval Harness")
    print(
        f"Run #{detail.get('id')}  label={detail.get('label')}  "
        f"source={detail.get('source')}  created={detail.get('created_at')}"
    )
    print("")
    header = (
        f"{'Cases':>5}  {'Passed':>6}  {'Failed':>6}  {'PassRate':>8}  "
        f"{'Safety':>6}  {'AvgSteps':>8}  {'ToolErr':>7}  {'Gate':>7}"
    )
    print(header)
    print("-" * len(header))
    print(
        f"{detail.get('total_cases', 0):>5}  {detail.get('passed_cases', 0):>6}  "
        f"{detail.get('failed_cases', 0):>6}  {detail.get('pass_rate', 0.0):>8.4f}  "
        f"{detail.get('safety_violations', 0):>6}  {detail.get('avg_steps', 0.0):>8.2f}  "
        f"{detail.get('tool_error_rate', 0.0):>7.4f}  {gate:>7}"
    )
    reasons = ((detail.get("summary") or {}).get("gate") or {}).get("reasons") or []
    if reasons:
        print("")
        print("Gate failure reasons:")
        for reason in reasons:
            print(f"  - {reason}")
    clusters = detail.get("failure_clusters") or []
    if clusters:
        print("")
        print("Failure clusters:")
        for group in clusters:
            ids = ", ".join(group.get("case_ids") or [])
            print(
                f"  - {group.get('cluster')} x{group.get('count')} "
                f"[{group.get('normalized_reason')}] -> {ids}"
            )
    print("")
    print(f"RELEASE GATE: {gate}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        overrides = _load_overrides(args.trace_overrides)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    temp_dir = None
    db_url = args.database_url
    if not db_url:
        temp_dir = tempfile.TemporaryDirectory(prefix="nexus-eval-cli-")
        db_path = Path(temp_dir.name) / "eval_cli.db"
        db_url = f"sqlite:///{db_path.as_posix()}"

    try:
        connect_args = {"check_same_thread": False} if db_url.startswith("sqlite") else {}
        engine = create_engine(db_url, connect_args=connect_args)
        svc.ensure_eval_schema(engine)
        Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        with Session() as db:
            detail = svc.run_eval(
                db,
                label=args.label,
                suite_name=args.suite_name,
                source=args.source,
                category=args.category,
                tag=args.tag,
                min_pass_rate=args.min_pass_rate,
                max_tool_error_rate=args.max_tool_error_rate,
                trace_overrides=overrides,
            )
        _print_summary(detail)
        return 0 if detail.get("gate_passed") else 1
    except svc.EvalError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # pragma: no cover - defensive CLI guard
        print(f"ERROR: eval runner failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if temp_dir is not None:
            try:
                temp_dir.cleanup()
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
