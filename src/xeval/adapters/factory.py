"""Select a protocol adapter once at the connection boundary."""

from xeval.adapters.base import AgentAdapter
from xeval.adapters.workstation import WorkstationAdapter
from xeval.adapters.xagent import XAgentAdapter
from xeval.config.agent import ConnectionConfig


def create_adapter(config: ConnectionConfig) -> AgentAdapter:
    """Construct the selected adapter; the caller owns and must close it."""
    adapters = {"xagent": XAgentAdapter, "xagent-workstation": WorkstationAdapter}
    return adapters[config.adapter](config)
