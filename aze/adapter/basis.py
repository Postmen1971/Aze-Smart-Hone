"""Schnittstelle für Geräteadapter.

Jeder Adapter (Simulation, später Tuya Cloud, evtl. lokal) bietet dieselben
drei Funktionen. Die Engine kennt nur diese Schnittstelle – deshalb müssen
Regeln beim Wechsel von Simulation zu Tuya oder auf den Raspberry Pi nicht
neu geschrieben werden.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional


class VerbindungsFehler(Exception):
    """Cloud/Adapter nicht erreichbar (Netzwerk, API-Limit, Server-Fehler)."""


@dataclass
class GeraeteZustand:
    online: Optional[bool]               # None = unbekannt
    werte: dict = field(default_factory=dict)


@dataclass
class BefehlsAntwort:
    angenommen: bool                     # nur: Cloud hat den Befehl entgegengenommen
    meldung: str = ""


Rueckruf = Callable[[str, GeraeteZustand], Awaitable[None]]


class GeraeteAdapter(ABC):
    #: True = es werden keine echten Geräte geschaltet
    ist_simulation: bool = True
    name: str = "Adapter"

    def __init__(self):
        self._rueckrufe: list = []

    def abonnieren(self, rueckruf: Rueckruf):
        """Rückruf für Geräteereignisse (Zustandsänderungen) registrieren."""
        self._rueckrufe.append(rueckruf)

    async def _melden(self, geraet_id: str, zustand: GeraeteZustand):
        for r in list(self._rueckrufe):
            await r(geraet_id, zustand)

    @abstractmethod
    async def zustand_lesen(self, geraet_id: str) -> GeraeteZustand:
        """Aktuellen Zustand gezielt abfragen. Wirft VerbindungsFehler."""

    @abstractmethod
    async def befehl_senden(self, geraet_id: str, eigenschaft: str, wert) -> BefehlsAntwort:
        """Befehl senden. Erfolg heißt NUR 'angenommen', nicht 'ausgeführt'."""

    async def starten(self):
        pass

    async def beenden(self):
        pass
