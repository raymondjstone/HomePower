"""Adapter contract. The controller only talks to this, never to a vendor protocol."""
from __future__ import annotations

from abc import ABC, abstractmethod

from ..core.models import Actual, DeviceConfig, Desired


class DeviceAdapter(ABC):
    def __init__(self, config: DeviceConfig) -> None:
        self.config = config

    async def keepalive(self) -> None:
        """Called periodically while a battery is under forced control (default: nothing)."""

    async def renew(self) -> None:
        """Send again a command that runs out on the battery's side, when it is due (default: nothing). The controller calls
        it each cycle, under its send lock, only while it may write to the battery (#492)."""

    async def close(self) -> None:
        """Release connections (default: nothing to release)."""

    def fit(self, desired: Desired) -> Desired:
        """The instruction as this battery can take it, so what it reads back is compared with what it could be told
        (default: as it is)."""
        return desired

    @abstractmethod
    async def read(self) -> Actual:
        """Read current state. Must never write."""

    @abstractmethod
    async def apply(self, desired: Desired) -> None:
        """Translate a neutral Desired into vendor commands. Caller verifies by re-reading."""
