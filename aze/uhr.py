"""Uhr mit Zeitraffer.

Im Normalbetrieb ist faktor=1.0 (echte Zeit). In Tests und in der Demo läuft
die Zeit schneller (z. B. faktor=0.01: 7 Sekunden dauern 70 ms), damit
Wartezeiten nicht wirklich abgewartet werden müssen.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta
from typing import Optional


class Uhr:
    def __init__(self, faktor: float = 1.0, start: Optional[datetime] = None):
        if faktor <= 0:
            raise ValueError("Zeitfaktor muss größer als 0 sein")
        self.faktor = faktor
        self._real0 = time.monotonic()
        self._virt0 = start or datetime.now()

    def jetzt(self) -> datetime:
        return self._virt0 + timedelta(seconds=(time.monotonic() - self._real0) / self.faktor)

    def sekunden(self) -> float:
        """Virtuelle Sekunden seit Start (monoton)."""
        return (time.monotonic() - self._real0) / self.faktor

    async def schlafe(self, sekunden: float):
        await asyncio.sleep(max(0.0, sekunden) * self.faktor)

    def echt(self, sekunden: float) -> float:
        return sekunden * self.faktor
