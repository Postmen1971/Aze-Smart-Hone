"""Dauerhafte Ablage: Regelversionen, Regelstatus, gemerkte Werte.

Alles als JSON-Dateien in einem Ordner – läuft genauso auf einem Raspberry Pi.
Dateien werden atomar geschrieben (erst temporär, dann umbenennen), damit ein
Stromausfall keine halbe Datei hinterlässt.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path


def _atomar_schreiben(pfad: Path, daten):
    tmp = pfad.with_suffix(pfad.suffix + ".tmp")
    tmp.write_text(json.dumps(daten, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, pfad)


def _lesen(pfad: Path, standard):
    if not pfad.exists():
        return standard
    try:
        return json.loads(pfad.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        # Beschädigte Datei sichern und mit Standardwerten weitermachen
        pfad.rename(pfad.with_suffix(pfad.suffix + ".defekt"))
        return standard


class Speicher:
    def __init__(self, ordner):
        self.ordner = Path(ordner)
        self.ordner.mkdir(parents=True, exist_ok=True)
        self._regeln_pfad = self.ordner / "regeln.json"
        self._zustand_pfad = self.ordner / "zustand.json"
        self.regeln = _lesen(self._regeln_pfad, {"regeln": {}})
        self.zustand = _lesen(self._zustand_pfad, {"gemerkt": {}, "laufend": []})

    # ------------------------------------------------------------ Regeln
    def version_speichern(self, name: str, quelltext: str, kommentar: str = "") -> int:
        eintrag = self.regeln["regeln"].setdefault(
            name, {"versionen": [], "status": "aktiv", "freigegeben": False})
        h = hashlib.sha256(quelltext.strip().encode("utf-8")).hexdigest()[:16]
        if eintrag["versionen"] and eintrag["versionen"][-1]["hash"] == h:
            return eintrag["versionen"][-1]["version"]
        version = len(eintrag["versionen"]) + 1
        eintrag["versionen"].append({
            "version": version, "zeit": datetime.now().isoformat(timespec="seconds"),
            "hash": h, "quelltext": quelltext, "kommentar": kommentar})
        if version > 1:
            eintrag["freigegeben"] = False   # geänderte Regel muss neu freigegeben werden
        _atomar_schreiben(self._regeln_pfad, self.regeln)
        return version

    def versionen(self, name: str) -> list:
        return self.regeln["regeln"].get(name, {}).get("versionen", [])

    def aktuelle_quelltexte(self) -> list:
        return [(n, e["versionen"][-1]["quelltext"]) for n, e in self.regeln["regeln"].items()
                if e["versionen"] and not e.get("geloescht")]

    def regel_info(self, name: str) -> dict:
        return self.regeln["regeln"].get(name, {})

    def regel_setzen(self, name: str, **werte):
        eintrag = self.regeln["regeln"].setdefault(
            name, {"versionen": [], "status": "aktiv", "freigegeben": False})
        eintrag.update(werte)
        _atomar_schreiben(self._regeln_pfad, self.regeln)

    # ------------------------------------------------------------ Laufzeitzustand
    def gemerkt(self) -> dict:
        return dict(self.zustand.get("gemerkt", {}))

    def merken(self, schluessel: str, wert):
        self.zustand.setdefault("gemerkt", {})[schluessel] = wert
        _atomar_schreiben(self._zustand_pfad, self.zustand)

    def laufend(self) -> list:
        return list(self.zustand.get("laufend", []))

    def laufend_setzen(self, namen):
        self.zustand["laufend"] = sorted(set(namen))
        _atomar_schreiben(self._zustand_pfad, self.zustand)
