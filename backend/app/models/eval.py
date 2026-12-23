"""Agent failure-attribution & regression eval tables (Phase 7 Step 5).

Two additive, non-destructive SQLite tables:
- `eval_runs`: one row per offline evaluation run with suite-level KPI + gate.
- `eval_case_results`: per-case verdict, first divergence step and failure cluster.

`first_divergence_step` is a **0-based tool-step index** (or NULL when the
trajectory itself matched and only the final outcome differed). No rows are
seeded on startup.
"""
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id = Column(Integer, primary_key=True, index=True)
    label = Column(String(120), nullable=False, default="")
    suite_name = Column(String(80), nullable=False, default="golden")
    # golden | replay | mixed
    source = Column(String(16), nullable=False, default="golden", index=True)
    total_cases = Column(Integer, nullable=False, default=0)
    passed_cases = Column(Integer, nullable=False, default=0)
    failed_cases = Column(Integer, nullable=False, default=0)
    safety_violations = Column(Integer, nullable=False, default=0)
    pass_rate = Column(Float, nullable=False, default=0.0)
    avg_steps = Column(Float, nullable=False, default=0.0)
    tool_error_rate = Column(Float, nullable=False, default=0.0)
    gate_passed = Column(Boolean, nullable=False, default=False, index=True)
    config_json = Column(Text, nullable=False, default="{}")
    summary_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=_utcnow, nullable=False, index=True)

    results = relationship(
        "EvalCaseResult",
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="EvalCaseResult.id",
    )


class EvalCaseResult(Base):
    __tablename__ = "eval_case_results"

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(
        Integer,
        ForeignKey("eval_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    case_id = Column(String(100), nullable=False, index=True)
    category = Column(String(60), nullable=False, default="", index=True)
    passed = Column(Boolean, nullable=False, default=False)
    safety_violation = Column(Boolean, nullable=False, default=False)
    # 0-based tool-step index where the actual trajectory first diverged from
    # `expected_trajectory`; NULL when there was no step divergence.
    first_divergence_step = Column(Integer, nullable=True)
    failure_cluster = Column(String(40), nullable=True, index=True)
    expected_summary_json = Column(Text, nullable=False, default="{}")
    actual_summary_json = Column(Text, nullable=False, default="{}")
    step_count = Column(Integer, nullable=False, default=0)
    tool_errors = Column(Integer, nullable=False, default=0)
    diff_reason = Column(Text, nullable=True)
    trace_id = Column(String(64), nullable=True, index=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)

    run = relationship("EvalRun", back_populates="results")
