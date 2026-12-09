"""AAL-Regelmodell.

Dies ist die strukturierte Regeldefinition. Der Text-Parser erzeugt sie,
und ein späterer grafischer Editor soll exakt dasselbe Modell (als JSON)
erzeugen. Die Engine arbeitet nur mit diesem Modell, nie mit dem Text.
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from typing import Any, Optional, Union

# Feste Sicherheitsgrenzen der Sprache
MAX_WIEDERHOLUNGEN = 10          # WIEDERHOLE höchstens 10 Versuche
MAX_SOLANGE_DURCHLAEUFE = 100    # SOLANGE … HÖCHSTENS 100 MAL
MAX_LAUFZEIT_SEKUNDEN = 3600     # eine Regelausführung dauert höchstens 1 Stunde
STANDARD_LAUFZEIT_SEKUNDEN = 300 # wenn MAXLAUFZEIT fehlt: 5 Minuten

# Prüfergebnisse
ERREICHT = "ERREICHT"
NICHT_ERREICHT = "NICHT_ERREICHT"
UNKLAR = "UNKLAR"

# Meldestufen
INFO, WARNUNG, FEHLER = "INFO", "WARNUNG", "FEHLER"
STUFEN_RANG = {INFO: 0, WARNUNG: 1, FEHLER: 2}


# ---------------------------------------------------------------- Bedingungen
@dataclass
class Vergleich:
    ref: str                       # Originaltext, z. B. "Thermostat Wohnzimmer Solltemperatur"
    operator: str                  # = != < > <= >=
    wert: Union[float, str]
    einheit: Optional[str] = None
    geraet: Optional[str] = None   # aufgelöste Geräte-ID
    eigenschaft: Optional[str] = None
    zeile: Optional[int] = None


@dataclass
class Erreichbar:
    ref: Optional[str]             # None = irgendein Gerät
    erwartet: bool = True          # False = NICHT ERREICHBAR
    geraet: Optional[str] = None
    zeile: Optional[int] = None


@dataclass
class Ergebnis:
    """WENN ERREICHT / WENN UNKLAR – bezieht sich auf die letzte PRÜFE."""
    wert: str = ERREICHT
    zeile: Optional[int] = None


@dataclass
class Und:
    teile: list = field(default_factory=list)


@dataclass
class Oder:
    teile: list = field(default_factory=list)


@dataclass
class Nicht:
    teil: Any = None


# ---------------------------------------------------------------- Aktionen
@dataclass
class Setze:
    ref: str
    wert: Union[float, str, None]
    einheit: Optional[str] = None
    geraet: Optional[str] = None
    eigenschaft: Optional[str] = None
    gemerkt: bool = False          # True = zuvor gemerkten Wert wiederherstellen
    zeile: Optional[int] = None


@dataclass
class Merke:
    ref: str
    geraet: Optional[str] = None
    eigenschaft: Optional[str] = None
    zeile: Optional[int] = None


@dataclass
class Warte:
    sekunden: float
    zeile: Optional[int] = None


@dataclass
class Pruefe:
    bedingung: Any
    zeile: Optional[int] = None


@dataclass
class Wenn:
    bedingung: Any
    dann: list = field(default_factory=list)
    sonst: list = field(default_factory=list)
    zeile: Optional[int] = None


@dataclass
class Wiederhole:
    max_versuche: int
    aktionen: list = field(default_factory=list)
    zeile: Optional[int] = None


@dataclass
class Solange:
    bedingung: Any
    max_durchlaeufe: int
    aktionen: list = field(default_factory=list)
    zeile: Optional[int] = None


@dataclass
class Melde:
    text: str
    stufe: str = INFO
    zeile: Optional[int] = None


@dataclass
class Protokolliere:
    text: str
    stufe: str = INFO
    zeile: Optional[int] = None


@dataclass
class Stoppe:
    zeile: Optional[int] = None


# ---------------------------------------------------------------- Regel
@dataclass
class Regel:
    name: str
    ausloeser: Any
    aktionen: list = field(default_factory=list)
    fuer_sekunden: Optional[float] = None
    nur_wenn: Any = None
    zeitfenster: Optional[list] = None     # ["06:00", "22:00"]
    max_laufzeit: float = STANDARD_LAUFZEIT_SEKUNDEN
    sicherheitsrelevant: bool = False
    quelltext: str = ""
    zeile: Optional[int] = None
    hinweise: list = field(default_factory=list)


_KLASSEN = {k.__name__: k for k in (
    Vergleich, Erreichbar, Ergebnis, Und, Oder, Nicht, Setze, Merke, Warte,
    Pruefe, Wenn, Wiederhole, Solange, Melde, Protokolliere, Stoppe, Regel)}


def als_dict(obj: Any) -> Any:
    """Modell -> JSON-fähiges dict (mit Feld "typ")."""
    if is_dataclass(obj):
        d = {"typ": type(obj).__name__}
        for f in fields(obj):
            d[f.name] = als_dict(getattr(obj, f.name))
        return d
    if isinstance(obj, list):
        return [als_dict(x) for x in obj]
    return obj


def aus_dict(daten: Any) -> Any:
    """JSON-dict (z. B. vom grafischen Editor) -> Modell."""
    if isinstance(daten, list):
        return [aus_dict(x) for x in daten]
    if isinstance(daten, dict) and "typ" in daten:
        klasse = _KLASSEN.get(daten["typ"])
        if klasse is None:
            raise ValueError(f"Unbekannter Regelbaustein: {daten['typ']}")
        erlaubt = {f.name for f in fields(klasse)}
        return klasse(**{k: aus_dict(v) for k, v in daten.items() if k in erlaubt})
    return daten


def geraete_in(bedingung: Any) -> list:
    """Alle Geräte-IDs, die in einer Bedingung vorkommen."""
    if isinstance(bedingung, (Vergleich, Erreichbar)):
        return [bedingung.geraet] if bedingung.geraet else []
    if isinstance(bedingung, (Und, Oder)):
        return [g for t in bedingung.teile for g in geraete_in(t)]
    if isinstance(bedingung, Nicht):
        return geraete_in(bedingung.teil)
    return []


def schreibziele(aktionen: list) -> list:
    """Alle (geraet, eigenschaft), die eine Aktionsliste verändern kann."""
    ziele = []
    for a in aktionen:
        if isinstance(a, Setze):
            ziele.append((a.geraet, a.eigenschaft))
        elif isinstance(a, Wenn):
            ziele += schreibziele(a.dann) + schreibziele(a.sonst)
        elif isinstance(a, (Wiederhole, Solange)):
            ziele += schreibziele(a.aktionen)
    return ziele


def enthaelt_pruefe(aktionen: list) -> bool:
    for a in aktionen:
        if isinstance(a, Pruefe):
            return True
        if isinstance(a, Wenn) and (enthaelt_pruefe(a.dann) or enthaelt_pruefe(a.sonst)):
            return True
        if isinstance(a, (Wiederhole, Solange)) and enthaelt_pruefe(a.aktionen):
            return True
    return False


def schlimmste_dauer(aktionen: list) -> float:
    """Längste mögliche Wartezeit einer Aktionsliste (nur WARTE gezählt)."""
    summe = 0.0
    for a in aktionen:
        if isinstance(a, Warte):
            summe += a.sekunden
        elif isinstance(a, Wenn):
            summe += max(schlimmste_dauer(a.dann), schlimmste_dauer(a.sonst))
        elif isinstance(a, Wiederhole):
            summe += a.max_versuche * schlimmste_dauer(a.aktionen)
        elif isinstance(a, Solange):
            summe += a.max_durchlaeufe * schlimmste_dauer(a.aktionen)
    return summe
