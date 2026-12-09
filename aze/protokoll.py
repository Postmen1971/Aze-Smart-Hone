"""Ereignis- und Fehlerprotokoll.

Jeder Schritt wird mit eigenem Typ protokolliert. Wichtig: BEFEHL_GESENDET,
BEFEHL_ANGENOMMEN und BESTAETIGT sind drei verschiedene Dinge.
Geheimnisse (Token, Schlüssel, Passwörter) werden vor dem Speichern entfernt.
"""
from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional

# Ereignistypen
REGEL_START = "REGEL_START"
REGEL_ENDE = "REGEL_ENDE"
REGEL_UEBERSPRUNGEN = "REGEL_UEBERSPRUNGEN"
BEFEHL_GESENDET = "BEFEHL_GESENDET"          # wir haben den Befehl abgeschickt
BEFEHL_ANGENOMMEN = "BEFEHL_ANGENOMMEN"      # Cloud/Adapter hat ihn angenommen (noch keine Bestätigung!)
BEFEHL_ABGELEHNT = "BEFEHL_ABGELEHNT"
BEFEHL_NICHT_GESENDET = "BEFEHL_NICHT_GESENDET"
TROCKENLAUF = "TROCKENLAUF"
ZUSTAND_GELESEN = "ZUSTAND_GELESEN"          # gezielte Statusabfrage
ZUSTAND_GEMELDET = "ZUSTAND_GEMELDET"        # Gerät/Cloud hat Änderung gemeldet
PRUEFUNG = "PRUEFUNG"                        # Ergebnis von PRÜFE (ERREICHT/NICHT_ERREICHT/UNKLAR)
WIEDERHOLUNG = "WIEDERHOLUNG"
MELDUNG = "MELDUNG"
PROTOKOLL = "PROTOKOLL"
KONFLIKT = "KONFLIKT"
SYSTEM = "SYSTEM"
FEHLER_TYP = "FEHLER"

_GEHEIM = re.compile(r"(token|secret|geheim|passwort|password|schluessel|schlüssel|api[_-]?key|access[_-]?id)", re.I)


def bereinigen(daten):
    """Entfernt Werte, deren Schlüssel nach Geheimnis aussehen."""
    if isinstance(daten, dict):
        return {k: ("***" if _GEHEIM.search(str(k)) else bereinigen(v)) for k, v in daten.items()}
    if isinstance(daten, list):
        return [bereinigen(x) for x in daten]
    return daten


@dataclass
class Eintrag:
    zeit: str
    typ: str
    stufe: str
    text: str
    regel: Optional[str] = None
    geraet: Optional[str] = None
    daten: dict = field(default_factory=dict)


class Protokoll:
    def __init__(self, datei: Optional[Path] = None, max_eintraege: int = 2000,
                 zeitgeber: Optional[Callable] = None):
        self.eintraege: deque = deque(maxlen=max_eintraege)
        self.datei = Path(datei) if datei else None
        self.zeitgeber = zeitgeber
        self.zuhoerer: list = []
        if self.datei:
            self.datei.parent.mkdir(parents=True, exist_ok=True)

    def schreibe(self, typ: str, text: str, stufe: str = "INFO", regel: str = None,
                 geraet: str = None, **daten) -> Eintrag:
        from datetime import datetime
        zeit = (self.zeitgeber() if self.zeitgeber else datetime.now()).isoformat(timespec="milliseconds")
        e = Eintrag(zeit, typ, stufe, text, regel, geraet, bereinigen(daten))
        self.eintraege.append(e)
        if self.datei:
            with self.datei.open("a", encoding="utf-8") as f:
                f.write(json.dumps(asdict(e), ensure_ascii=False) + "\n")
        for z in list(self.zuhoerer):
            try:
                z(e)
            except Exception:
                pass
        return e

    def filtern(self, typ: str = None, regel: str = None, stufe: str = None) -> list:
        return [e for e in self.eintraege
                if (typ is None or e.typ == typ)
                and (regel is None or e.regel == regel)
                and (stufe is None or e.stufe == stufe)]

    def letzte(self, anzahl: int = 50) -> list:
        return [asdict(e) for e in list(self.eintraege)[-anzahl:]]

    def als_text(self, eintraege=None) -> str:
        zeilen = []
        for e in (eintraege if eintraege is not None else self.eintraege):
            uhr = e.zeit[11:23] if len(e.zeit) > 11 else e.zeit
            symbol = {"INFO": " ", "WARNUNG": "!", "FEHLER": "X"}.get(e.stufe, " ")
            regel = f"[{e.regel}] " if e.regel else ""
            zeilen.append(f"{uhr} {symbol} {e.typ:<21} {regel}{e.text}")
        return "\n".join(zeilen)
