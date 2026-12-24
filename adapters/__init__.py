"""Storage adapters package.
a
Swap between fast in-memory fakes (STORAGE_MODE=memory) and real
MongoDB + TimescaleDB backends (STORAGE_MODE=real) without changing
any ingestion or API route logic.
"""

from adapters.base import MetadataStore, TelemetryStore
from adapters.memory import InMemoryMetadataStore, InMemoryTelemetryStore

__all__ = [
    "MetadataStore",
    "TelemetryStore",
    "InMemoryMetadataStore",
    "InMemoryTelemetryStore",
]
