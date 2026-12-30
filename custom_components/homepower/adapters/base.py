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

    def behind(self, desired: Desired, soc: float | None = None) -> str | None:
        """Why a command the battery reads as following must be sent all the same, in words for the activity log; None: it need
        not be (#1207, #1208). `soc`: its charge level now."""
        return None

    def clung(self) -> bool:
        """Did the battery, handed back and confirmed, go under control again by itself, so that it must be told again (#1211)?"""
        return False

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
