from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    project_directory: str
    rtl_files: list[str] = Field(min_length=1, max_length=100)
    top_module: str = Field(min_length=1, max_length=128)
    design_description: str = Field(default="", max_length=4000)
    pdk_id: str | None = None
    architecture: dict[str, Any] = Field(default_factory=dict)
    objectives: dict[str, Any] = Field(default_factory=dict)
    constraints: dict[str, Any] = Field(default_factory=dict)
    resources: dict[str, Any] = Field(default_factory=dict)

    @field_validator("top_module")
    @classmethod
    def valid_identifier(cls, value: str) -> str:
        if not IDENTIFIER.fullmatch(value):
            raise ValueError("top_module must be a Verilog module identifier")
        return value


class PDKScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    root: str


class ConstraintSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    clock_port: str | None = Field(default=None, max_length=128)
    clock_period_ns: float | None = Field(default=None, gt=0, le=1_000_000)
    clock_uncertainty_ns: float | None = Field(default=None, ge=0, le=1_000_000)
    clock_latency_ns: float | None = Field(default=None, ge=0, le=1_000_000)
    input_delay_ns: float | None = Field(default=None, ge=0, le=1_000_000)
    output_delay_ns: float | None = Field(default=None, ge=0, le=1_000_000)
    input_transition_ps: float | None = Field(default=None, ge=0, le=1_000_000)
    output_load_ff: float | None = Field(default=None, ge=0, le=1_000_000)
    false_paths: list[str] = Field(default_factory=list, max_length=100)
    multicycle_paths: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    clock_groups: list[list[str]] = Field(default_factory=list, max_length=32)
    generated_clocks: list[dict[str, Any]] = Field(default_factory=list, max_length=32)

    @field_validator("clock_port")
    @classmethod
    def valid_clock_port(cls, value: str | None) -> str | None:
        if value is not None and not IDENTIFIER.fullmatch(value):
            raise ValueError("clock_port must be a Verilog identifier")
        return value


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    mapping_liberties: list[str] = Field(min_length=1, max_length=64)
    timing_liberty: str
    backends: list[str] = Field(default_factory=lambda: ["xabc", "stock-abc"], min_length=1, max_length=2)
    objective: str = "balanced"
    max_area: float | None = Field(default=None, gt=0)
    max_delay: float | None = Field(default=None, gt=0)
    max_experiments: int = Field(default=4, ge=1, le=100)
    max_parallel_jobs: int = Field(default=1, ge=1, le=32)
    workers: int = Field(default=4, ge=1, le=256)
    timeout_seconds: int = Field(default=3600, ge=1, le=604800)
    frontend: str = "slang"
    scenario_config: str | None = None
    enable_deepseek: bool = False

    @field_validator("backends")
    @classmethod
    def allowed_backends(cls, value: list[str]) -> list[str]:
        if not value or len(set(value)) != len(value):
            raise ValueError("backends must be a non-empty list without duplicates")
        if any(backend not in {"xabc", "stock-abc"} for backend in value):
            raise ValueError("backends may contain only xabc and stock-abc")
        return value

    @field_validator("objective")
    @classmethod
    def allowed_objective(cls, value: str) -> str:
        if value not in {"timing", "area", "balanced", "mcmm"}:
            raise ValueError("objective must be timing, area, balanced, or mcmm")
        return value

    @field_validator("frontend")
    @classmethod
    def allowed_frontend(cls, value: str) -> str:
        if value not in {"slang", "verilog"}:
            raise ValueError("frontend must be slang or verilog")
        return value


class ProjectConstraintsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    constraints: ConstraintSpec


class ArchitectureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    frontend: str = "slang"

    @field_validator("frontend")
    @classmethod
    def valid_frontend(cls, value: str) -> str:
        if value not in {"slang", "verilog"}:
            raise ValueError("frontend must be slang or verilog")
        return value


class AnalyzeReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report: str
