"""Typed collaborators shared by Trial scheduling and batch execution."""

from collections.abc import Callable
from typing import TypeAlias

from xeval.adapters.base import AgentAdapter
from xeval.config.agent import ConnectionConfig
from xeval.domain.results import TrialResult
from xeval.domain.tasks import Task

AdapterFactory: TypeAlias = Callable[[ConnectionConfig], AgentAdapter]
ProgressCallback: TypeAlias = Callable[[Task, int, TrialResult | None], None]

RegradeProgressCallback: TypeAlias = Callable[[Task, int, int, TrialResult | None], None]
