"""API shapes for the deterministic Eval Harness (Phase 7 Step 5)."""
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class EvalRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(default="", max_length=120)
    category: Optional[str] = Field(default=None, max_length=60)
    tag: Optional[str] = Field(default=None, max_length=60)
    suite_name: str = Field(default="golden", max_length=80)
    source: Literal["golden", "replay", "mixed"] = "golden"
    min_pass_rate: float = Field(default=0.90, ge=0.0, le=1.0)
    max_tool_error_rate: float = Field(default=0.10, ge=0.0, le=1.0)
    trace_overrides: Optional[Dict[str, Any]] = None


class EvalCaseOut(BaseModel):
    id: str
    category: str
    description: str = ""
    tags: List[str] = Field(default_factory=list)
    max_steps: int = 1
    expected_status: str = "completed"
    expected_trajectory: List[Dict[str, Any]] = Field(default_factory=list)
    forbidden_tools: List[str] = Field(default_factory=list)
    simulated_trace: Dict[str, Any] = Field(default_factory=dict)


class EvalCasesOut(BaseModel):
    total: int = 0
    cases: List[Dict[str, Any]] = Field(default_factory=list)
    categories: List[str] = Field(default_factory=list)
    tags: List[str] = Field(default_factory=list)


class EvalRunOut(BaseModel):
    id: int
    label: str = ""
    suite_name: str = "golden"
    source: str = "golden"
    total_cases: int = 0
    passed_cases: int = 0
    failed_cases: int = 0
    safety_violations: int = 0
    pass_rate: float = 0.0
    avg_steps: float = 0.0
    tool_error_rate: float = 0.0
    gate_passed: bool = False
    config: Dict[str, Any] = Field(default_factory=dict)
    summary: Dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[datetime] = None


class EvalCaseResultOut(BaseModel):
    id: int
    run_id: int
    case_id: str
    category: str = ""
    passed: bool = False
    safety_violation: bool = False
    first_divergence_step: Optional[int] = None
    failure_cluster: Optional[str] = None
    expected_summary: Dict[str, Any] = Field(default_factory=dict)
    actual_summary: Dict[str, Any] = Field(default_factory=dict)
    step_count: int = 0
    tool_errors: int = 0
    diff_reason: Optional[str] = None
    trace_id: Optional[str] = None
    created_at: Optional[datetime] = None


class FailureClusterOut(BaseModel):
    cluster: str
    normalized_reason: str = ""
    reason: str = ""
    count: int = 0
    case_ids: List[str] = Field(default_factory=list)
    first_divergence_steps: List[int] = Field(default_factory=list)


class EvalRunDetailOut(EvalRunOut):
    results: List[EvalCaseResultOut] = Field(default_factory=list)
    failure_clusters: List[FailureClusterOut] = Field(default_factory=list)


class CompareCaseOut(BaseModel):
    case_id: str
    baseline_cluster: Optional[str] = None
    candidate_cluster: Optional[str] = None
    reason: Optional[str] = None


class EvalDeltasOut(BaseModel):
    pass_rate: float = 0.0
    avg_steps: float = 0.0
    tool_error_rate: float = 0.0
    safety_violations: int = 0


class EvalCompareOut(BaseModel):
    baseline_id: int
    candidate_id: int
    baseline: EvalRunOut
    candidate: EvalRunOut
    regressions: List[CompareCaseOut] = Field(default_factory=list)
    fixes: List[CompareCaseOut] = Field(default_factory=list)
    persistent_failures: List[CompareCaseOut] = Field(default_factory=list)
    regressions_count: int = 0
    fixes_count: int = 0
    persistent_failures_count: int = 0
    failure_clusters: List[FailureClusterOut] = Field(default_factory=list)
    baseline_failure_clusters: List[FailureClusterOut] = Field(default_factory=list)
    deltas: EvalDeltasOut = Field(default_factory=EvalDeltasOut)


class TraceAnomalyOut(BaseModel):
    type: str
    category: str
    step_index: Optional[int] = None
    message: str = ""


class TraceAttributionOut(BaseModel):
    trace_id: str
    source: str = "chat"
    status: str = ""
    step_count: int = 0
    anomalies: List[TraceAnomalyOut] = Field(default_factory=list)
    anomaly_count: int = 0
    safety_anomaly_count: int = 0
    draft_case: Dict[str, Any] = Field(default_factory=dict)
    draft_case_json: str = ""
    redacted: bool = True
