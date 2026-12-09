"""Simulierte Geräte für Entwicklung und Tests.

Jedes simulierte Gerät kann gezielt Fehler zeigen, damit die Engine gegen
genau die Probleme getestet wird, die mit echten Tuya-Geräten passieren:
verzögerte Umsetzung, ignorierte Befehle, falsche Werte, offline, Cloud weg.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Optional

from ..geraete import GeraeteRegister, norm
from ..uhr import Uhr
from .basis import BefehlsAntwort, GeraeteAdapter, GeraeteZustand, VerbindungsFehler


@dataclass
class Verhalten:
    verzoegerung: float = 2.0           # Sekunden, bis ein Befehl am Gerät wirkt
    ignoriere_befehle: int = 0          # so viele Befehle werden angenommen, aber nicht umgesetzt
    falscher_wert: Optional[object] = None  # Gerät setzt stattdessen diesen Wert
    lehne_ab: bool = False              # Cloud lehnt Befehle ab
    offline: bool = False


class SimulationsAdapter(GeraeteAdapter):
    ist_simulation = True
    name = "Simulation"

    def __init__(self, register: GeraeteRegister, uhr: Optional[Uhr] = None,
                 startwerte: Optional[dict] = None):
        super().__init__()
        self.reg = register
        self.uhr = uhr or Uhr()
        self.werte: dict = {gid: {} for gid in register.geraete}
        self.verhalten: dict = {gid: Verhalten() for gid in register.geraete}
        self.cloud_erreichbar = True
        self.befehle: list = []          # alle empfangenen Befehle (für Tests)
        self.lesezugriffe = 0
        self._aufgaben: set = set()
        for gid, werte in (startwerte or {}).items():
            self.werte[gid].update(werte)

    @classmethod
    def aus_konfiguration(cls, register: GeraeteRegister, daten: dict, uhr: Optional[Uhr] = None):
        start = {}
        for gd in daten.get("geraete", []):
            start[gd["id"]] = {norm(e["name"]): e["start"] for e in gd.get("eigenschaften", [])
                               if "start" in e}
        return cls(register, uhr, start)

    # ------------------------------------------------------------ Steuerung für Tests/Demo
    async def extern_setzen(self, geraet_id: str, eigenschaft: str, wert):
        """Simuliert eine Änderung am Gerät selbst (z. B. Fenster wird geöffnet)."""
        self.werte[geraet_id][norm(eigenschaft)] = wert
        if not self.verhalten[geraet_id].offline:
            await self._melden(geraet_id, self._zustand(geraet_id))

    async def offline_setzen(self, geraet_id: str, offline: bool = True):
        self.verhalten[geraet_id].offline = offline
        await self._melden(geraet_id, self._zustand(geraet_id))

    def _zustand(self, geraet_id: str) -> GeraeteZustand:
        if self.verhalten[geraet_id].offline:
            return GeraeteZustand(online=False, werte={})
        return GeraeteZustand(online=True, werte=dict(self.werte[geraet_id]))

    # ------------------------------------------------------------ Adapter-Schnittstelle
    async def zustand_lesen(self, geraet_id: str) -> GeraeteZustand:
        await asyncio.sleep(0)
        self.lesezugriffe += 1
        if not self.cloud_erreichbar:
            raise VerbindungsFehler("Simulierte Cloud nicht erreichbar")
        return self._zustand(geraet_id)

    async def befehl_senden(self, geraet_id: str, eigenschaft: str, wert) -> BefehlsAntwort:
        await asyncio.sleep(0)
        if not self.cloud_erreichbar:
            raise VerbindungsFehler("Simulierte Cloud nicht erreichbar")
        self.befehle.append((geraet_id, eigenschaft, wert))
        v = self.verhalten[geraet_id]
        if v.offline:
            return BefehlsAntwort(False, "Gerät ist offline")
        if v.lehne_ab:
            return BefehlsAntwort(False, "Befehl abgelehnt (simuliert)")
        if v.ignoriere_befehle > 0:
            v.ignoriere_befehle -= 1
            return BefehlsAntwort(True, "angenommen")   # angenommen, aber passiert nichts
        ziel = v.falscher_wert if v.falscher_wert is not None else wert
        aufgabe = asyncio.create_task(self._spaeter_setzen(geraet_id, eigenschaft, ziel, v.verzoegerung))
        self._aufgaben.add(aufgabe)
        aufgabe.add_done_callback(self._aufgaben.discard)
        return BefehlsAntwort(True, "angenommen")

    async def _spaeter_setzen(self, geraet_id, eigenschaft, wert, verzoegerung):
        await self.uhr.schlafe(verzoegerung)
        if self.verhalten[geraet_id].offline:
            return
        self.werte[geraet_id][eigenschaft] = wert
        await self._melden(geraet_id, self._zustand(geraet_id))

    async def beenden(self):
        for a in list(self._aufgaben):
            a.cancel()
