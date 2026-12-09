"""Geräteregister: welche Geräte gibt es, welche Eigenschaften haben sie.

Das Register ist unabhängig von Tuya. Später bekommt jede Eigenschaft einen
Tuya-Datenpunkt-Code (Feld "datenpunkt"), der erst nach Prüfung der echten
Geräte eingetragen wird.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

EINHEITEN = {
    "°c": "°C", "c": "°C", "grad": "°C", "°": "°C",
    "w": "W", "watt": "W", "kw": "kW", "kwh": "kWh",
    "%": "%", "prozent": "%", "v": "V", "volt": "V", "a": "A", "ampere": "A",
    "lux": "lx", "lx": "lx",
}


def norm(text: str) -> str:
    return " ".join(text.lower().split())


def einheit_norm(e: Optional[str]) -> Optional[str]:
    if e is None:
        return None
    return EINHEITEN.get(e.lower(), e)


@dataclass
class Eigenschaft:
    name: str
    typ: str = "zahl"                 # "zahl" | "zustand"
    einheit: Optional[str] = None
    schreibbar: bool = False
    werte: list = field(default_factory=list)   # erlaubte Zustände, z. B. ["OFFEN","GESCHLOSSEN"]
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    toleranz: float = 0.01
    datenpunkt: Optional[str] = None  # Tuya-DP-Code, erst nach Prüfung
    aliase: list = field(default_factory=list)
    skala: int = 0                    # Tuya-Rohwert / 10**skala, z. B. 70 -> 7.0
    abbildung: dict = field(default_factory=dict)  # Rohwert -> Zustand, z. B. {"true": "OFFEN"}

    def von_roh(self, roh):
        """Tuya-Rohwert -> AZE-Wert."""
        if self.typ == "zustand":
            schluessel = str(roh).lower()
            for k, v in self.abbildung.items():
                if str(k).lower() == schluessel:
                    return str(v).upper()
            return str(roh).upper()
        if isinstance(roh, bool) or roh is None:
            return roh
        try:
            return float(roh) / (10 ** self.skala)
        except (TypeError, ValueError):
            return None

    def zu_roh(self, wert):
        """AZE-Wert -> Tuya-Rohwert (für spätere Schreibzugriffe)."""
        if self.typ == "zustand":
            for k, v in self.abbildung.items():
                if str(v).upper() == str(wert).upper():
                    return {"true": True, "false": False}.get(str(k).lower(), k)
            return wert
        return round(float(wert) * (10 ** self.skala))

    @property
    def schluessel(self) -> str:
        return norm(self.name)


@dataclass
class Geraet:
    id: str
    name: str
    typ: str
    eigenschaften: dict
    standard: Optional[str] = None
    raum: Optional[str] = None
    aliase: list = field(default_factory=list)
    tuya_id: Optional[str] = None


class RegisterFehler(Exception):
    pass


class GeraeteRegister:
    def __init__(self, geraete: list):
        self.geraete = {g.id: g for g in geraete}

    # ------------------------------------------------------------ Laden
    @classmethod
    def aus_dict(cls, daten: dict) -> "GeraeteRegister":
        liste = []
        for gd in daten.get("geraete", []):
            eigenschaften = {}
            for ed in gd.get("eigenschaften", []):
                e = Eigenschaft(**{k: v for k, v in ed.items() if k != "start"})
                if e.typ == "zustand":
                    e.werte = [w.upper() for w in e.werte]
                e.einheit = einheit_norm(e.einheit)
                eigenschaften[e.schluessel] = e
            standard = norm(gd["standard"]) if gd.get("standard") else None
            liste.append(Geraet(id=gd["id"], name=gd["name"], typ=gd.get("typ", "allgemein"),
                                eigenschaften=eigenschaften, standard=standard,
                                raum=gd.get("raum"), aliase=gd.get("aliase", []),
                                tuya_id=gd.get("tuya_id")))
        return cls(liste)

    @classmethod
    def aus_datei(cls, pfad) -> "GeraeteRegister":
        return cls.aus_dict(json.loads(Path(pfad).read_text(encoding="utf-8")))

    # ------------------------------------------------------------ Abfragen
    def get(self, geraet_id: str) -> Geraet:
        return self.geraete[geraet_id]

    def eigenschaft(self, geraet_id: str, schluessel: str) -> Eigenschaft:
        return self.geraete[geraet_id].eigenschaften[schluessel]

    def anzeigename(self, geraet_id: str, schluessel: Optional[str] = None) -> str:
        g = self.geraete.get(geraet_id)
        if g is None:
            return geraet_id
        if schluessel is None:
            return g.name
        return f"{g.name} {g.eigenschaften[schluessel].name}"

    def aufloesen(self, text: str):
        """'Thermostat Wohnzimmer Solltemperatur' -> (Geraet, Eigenschaft)."""
        woerter = norm(text).split()
        bester, laenge = None, 0
        for g in self.geraete.values():
            for name in [g.name, *g.aliase]:
                nw = norm(name).split()
                if len(nw) > laenge and woerter[:len(nw)] == nw:
                    bester, laenge = g, len(nw)
        if bester is None:
            namen = ", ".join(sorted(g.name for g in self.geraete.values()))
            raise RegisterFehler(f"Unbekanntes Gerät „{text}“. Bekannte Geräte: {namen}")
        rest = " ".join(woerter[laenge:])
        if not rest:
            if not bester.standard:
                raise RegisterFehler(
                    f"Bei „{bester.name}“ fehlt die Eigenschaft, z. B. "
                    f"„{bester.name} {next(iter(bester.eigenschaften.values())).name}“")
            return bester, bester.eigenschaften[bester.standard]
        for e in bester.eigenschaften.values():
            if rest == e.schluessel or rest in [norm(a) for a in e.aliase]:
                return bester, e
        moegliche = ", ".join(e.name for e in bester.eigenschaften.values())
        raise RegisterFehler(f"„{bester.name}“ hat keine Eigenschaft „{rest}“. Möglich: {moegliche}")

    def wert_pruefen(self, e: Eigenschaft, wert, einheit, operator="=", schreibend=False):
        """Prüft einen Wert gegen die Eigenschaft und gibt ihn normalisiert zurück."""
        if schreibend and not e.schreibbar:
            raise RegisterFehler(f"„{e.name}“ kann nur gelesen, nicht gesetzt werden")
        if e.typ == "zustand":
            if operator not in ("=", "!="):
                raise RegisterFehler(f"Bei Zuständen wie „{e.name}“ sind nur = und ≠ erlaubt")
            w = str(wert).upper()
            if e.werte and w not in e.werte:
                raise RegisterFehler(f"„{wert}“ ist kein gültiger Zustand für {e.name}. "
                                     f"Erlaubt: {', '.join(e.werte)}")
            return w
        if not isinstance(wert, (int, float)):
            raise RegisterFehler(f"„{e.name}“ erwartet eine Zahl, nicht „{wert}“")
        if einheit is not None and e.einheit and einheit_norm(einheit) != e.einheit:
            raise RegisterFehler(f"Falsche Einheit „{einheit}“ für {e.name} (erwartet {e.einheit})")
        if schreibend:
            if e.minimum is not None and wert < e.minimum:
                raise RegisterFehler(f"{wert} ist kleiner als das Minimum {e.minimum} für {e.name}")
            if e.maximum is not None and wert > e.maximum:
                raise RegisterFehler(f"{wert} ist größer als das Maximum {e.maximum} für {e.name}")
        return float(wert)
