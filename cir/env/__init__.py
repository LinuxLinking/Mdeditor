"""Environment perception and conflict diagnosis."""

from cir.env.doctor import Diagnosis, EnvDoctor
from cir.env.plugin import EnvProbePlugin
from cir.env.probes import FixtureProbeRunner, RealProbeRunner
from cir.env.snapshot import (
    ConflictSignal,
    EnvSnapshot,
    MISSING_ENV_FACT,
    VERSION_CONFLICT,
    build_snapshot,
    evaluate_constraints,
)

__all__ = [
    "ConflictSignal",
    "Diagnosis",
    "EnvDoctor",
    "EnvProbePlugin",
    "EnvSnapshot",
    "FixtureProbeRunner",
    "MISSING_ENV_FACT",
    "RealProbeRunner",
    "VERSION_CONFLICT",
    "build_snapshot",
    "evaluate_constraints",
]
