"""Server-owned synthetic owner/stream/action grant; no external registration."""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from . import ledger_codec as c, protocol as p


@dataclass(frozen=True)
class Grant:
    owner: str
    stream: str
    action: str
    revision: int
    expires_at: int
    subscription: p.Subscription
    minimum_head: c.Head
    keys: c.Keys = field(repr=False)


class LedgerAuthority(ABC):
    @abstractmethod
    def resolve(self, *, owner: str, stream: str, action: str) -> Grant | None:
        """Return the exact current grant or deny; never infer broader rights."""

    @abstractmethod
    def projection_epoch(self) -> str:
        """Atomic pure epoch covering grant, keys, and identity/current expiry."""
