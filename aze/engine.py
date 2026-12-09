"""AZE Automatisierungs-Engine.

Führt AAL-Regeln aus – unabhängig vom Dashboard. Grundsätze:

* Ein Befehl gilt erst als erfolgreich, wenn PRÜFE den Zustand am Gerät
  bestätigt hat. „Angenommen“ von der Cloud reicht nicht.
* Jede Regel hat eine maximale Laufzeit, jede Schleife eine feste Grenze.
* Bei unklarem Zustand (offline, Cloud weg) wird nicht blind weitergeschaltet.
* Globales Befehlslimit pro Minute schützt vor Fehlerschleifen und API-Limits.
* Nach einem Neustart werden unterbrochene Abläufe NICHT fortgesetzt,
  sondern als Warnung gemeldet.
* Ohne Freigabe werden echte Geräte nie geschaltet (Trockenlauf).
"""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, time as dtime
from typing import Optional

from .aal.modell import (
    ERREICHT, FEHLER, INFO, NICHT_ERREICHT, STUFEN_RANG, UNKLAR, WARNUNG,
    Ergebnis, Erreichbar, Melde, Merke, Nicht, Oder, Protokolliere, Pruefe,
    Regel, Setze, Solange, Stoppe, Und, Vergleich, Warte, Wenn, Wiederhole,
    enthaelt_pruefe, geraete_in, schreibziele,
)
from .aal.parser import GEMERKT, parse
from .adapter.basis import GeraeteAdapter, GeraeteZustand, VerbindungsFehler
from .geraete import GeraeteRegister
from . import protokoll as P
from .protokoll import Protokoll
from .speicher import Speicher
from .uhr import Uhr

AKTIV, PAUSIERT, DEAKTIVIERT = "aktiv", "pausiert", "deaktiviert"
AMPEL_OK, AMPEL_WARNUNG, AMPEL_FEHLER = "OK", "WARNUNG", "FEHLER"


class _StoppSignal(Exception):
    pass


@dataclass
class _Zustand:
    online: Optional[bool] = None
    werte: dict = field(default_factory=dict)
    zeit: Optional[str] = None


@dataclass
class RegelZustand:
    regel: Regel
    status: str = AKTIV
    freigegeben: bool = False
    version: int = 1
    aufgabe: Optional[asyncio.Task] = None
    letzte_ausfuehrung: Optional[str] = None
    letztes_ergebnis: Optional[str] = None      # OK / WARNUNG / FEHLER
    letzte_meldung: Optional[str] = None
    letzter_start: Optional[float] = None       # virtuelle Sekunden
    vorher: Optional[bool] = None               # für Flankenerkennung
    seit: Optional[float] = None                # FÜR: seit wann erfüllt
    fuer_ausgeloest: bool = False
    offline_vorher: frozenset = frozenset()

    @property
    def laeuft(self) -> bool:
        return self.aufgabe is not None and not self.aufgabe.done()


@dataclass
class _Ausfuehrung:
    rz: RegelZustand
    trockenlauf: bool
    variablen: dict
    letzte_pruefung: Optional[str] = None
    pruefungen: int = 0
    stufe: str = INFO
    befehle: int = 0
    sperren: set = field(default_factory=set)

    def stufe_anheben(self, stufe: str):
        if STUFEN_RANG[stufe] > STUFEN_RANG[self.stufe]:
            self.stufe = stufe


class Engine:
    def __init__(self, register: GeraeteRegister, adapter: GeraeteAdapter,
                 protokoll: Optional[Protokoll] = None, uhr: Optional[Uhr] = None,
                 speicher: Optional[Speicher] = None, max_befehle_pro_minute: int = 30,
                 abfrage_intervall: Optional[float] = None, abklingzeit: float = 2.0):
        self.reg = register
        self.adapter = adapter
        self.uhr = uhr or Uhr()
        self.log = protokoll or Protokoll(zeitgeber=self.uhr.jetzt)
        if self.log.zeitgeber is None:
            self.log.zeitgeber = self.uhr.jetzt
        self.speicher = speicher
        self.max_befehle_pro_minute = max_befehle_pro_minute
        self.abfrage_intervall = abfrage_intervall
        self.abklingzeit = abklingzeit
        self.regeln: dict = {}
        self.zustaende: dict = {gid: _Zustand() for gid in register.geraete}
        self.gemerkt: dict = speicher.gemerkt() if speicher else {}
        self.sperren: dict = {}            # "geraet.eigenschaft" -> Regelname
        self._befehlszeiten: deque = deque()
        self._hintergrund: list = []
        self._gestartet = False
        self.meldungs_kanaele: list = []   # später: Push, Telegram, …
        adapter.abonnieren(self._bei_ereignis)

    # ================================================================ Regeln verwalten
    def regeln_laden(self, text: str, kommentar: str = "") -> list:
        """AAL-Text laden. Gleichnamige Regeln werden ersetzt (neue Version)."""
        neue = parse(text, self.reg)
        for r in neue:
            alt = self.regeln.get(r.name)
            if alt and alt.laeuft:
                raise RuntimeError(f"Regel „{r.name}“ läuft gerade – bitte erst stoppen")
        for r in neue:
            version, status, frei = 1, AKTIV, False
            if self.speicher:
                version = self.speicher.version_speichern(r.name, r.quelltext, kommentar)
                info = self.speicher.regel_info(r.name)
                status, frei = info.get("status", AKTIV), info.get("freigegeben", False)
            rz = RegelZustand(regel=r, status=status, freigegeben=frei, version=version)
            self.regeln[r.name] = rz
            if self._gestartet:
                self._ausloeser_initialisieren(rz)
            self.log.schreibe(P.SYSTEM, f"Regel geladen (Version {version}, Status {status})", regel=r.name)
            for h in r.hinweise:
                self.log.schreibe(P.SYSTEM, f"Hinweis: {h}", WARNUNG, regel=r.name)
        for k in self.konflikte():
            self.log.schreibe(P.KONFLIKT, k, WARNUNG)
        return neue

    def _regel(self, name: str) -> RegelZustand:
        if name not in self.regeln:
            raise KeyError(f"Regel „{name}“ gibt es nicht")
        return self.regeln[name]

    def _status_speichern(self, rz: RegelZustand):
        if self.speicher:
            self.speicher.regel_setzen(rz.regel.name, status=rz.status, freigegeben=rz.freigegeben)

    def pausieren(self, name: str):
        rz = self._regel(name)
        rz.status = PAUSIERT
        self._status_speichern(rz)
        self.log.schreibe(P.SYSTEM, "Regel pausiert", regel=name)

    def deaktivieren(self, name: str):
        rz = self._regel(name)
        rz.status = DEAKTIVIERT
        self._status_speichern(rz)
        self.log.schreibe(P.SYSTEM, "Regel deaktiviert", regel=name)

    def aktivieren(self, name: str):
        rz = self._regel(name)
        rz.status = AKTIV
        self._ausloeser_initialisieren(rz)   # nicht rückwirkend auslösen
        self._status_speichern(rz)
        self.log.schreibe(P.SYSTEM, "Regel aktiviert", regel=name)

    def freigeben(self, name: str, sicherheitsrelevant_bestaetigt: bool = False):
        """Erlaubt einer Regel, ECHTE Geräte zu schalten."""
        rz = self._regel(name)
        if rz.regel.sicherheitsrelevant and not sicherheitsrelevant_bestaetigt:
            raise PermissionError(f"„{name}“ ist sicherheitsrelevant – die Freigabe muss "
                                  f"ausdrücklich bestätigt werden")
        rz.freigegeben = True
        self._status_speichern(rz)
        self.log.schreibe(P.SYSTEM, "Regel für echte Geräte freigegeben", WARNUNG, regel=name)

    def freigabe_entziehen(self, name: str):
        rz = self._regel(name)
        rz.freigegeben = False
        self._status_speichern(rz)
        self.log.schreibe(P.SYSTEM, "Freigabe entzogen – nur noch Trockenlauf", regel=name)

    async def stoppen(self, name: str, grund: str = "manuell gestoppt"):
        rz = self._regel(name)
        if rz.laeuft:
            rz.aufgabe.cancel()
            try:
                await rz.aufgabe
            except (asyncio.CancelledError, Exception):
                pass
            self.log.schreibe(P.SYSTEM, f"Ausführung {grund}", WARNUNG, regel=name)

    async def alle_stoppen(self):
        for name in list(self.regeln):
            await self.stoppen(name, "durch NOT-STOPP beendet")

    async def manuell_starten(self, name: str) -> bool:
        return self._starten(self._regel(name), quelle=None, manuell=True)

    def konflikte(self) -> list:
        """Statische Prüfung: welche Regeln schalten dasselbe Ziel?"""
        hinweise = []
        namen = list(self.regeln)
        for i, a in enumerate(namen):
            za = set(schreibziele(self.regeln[a].regel.aktionen))
            for b in namen[i + 1:]:
                gemeinsam = za & set(schreibziele(self.regeln[b].regel.aktionen))
                for g, e in sorted(gemeinsam):
                    hinweise.append(f"„{a}“ und „{b}“ verändern beide {self.reg.anzeigename(g, e)}. "
                                    f"Laufen beide gleichzeitig, hat die neuere Auslösung Vorrang.")
        return hinweise

    # ================================================================ Start / Stopp
    async def starten(self):
        await self.adapter.starten()
        if self.speicher:
            for name in self.speicher.laufend():
                self.log.schreibe(P.SYSTEM, "Ausführung wurde durch Neustart unterbrochen und wird "
                                            "NICHT fortgesetzt. Bitte Gerätezustand prüfen.",
                                  WARNUNG, regel=name)
            self.speicher.laufend_setzen([])
            for name, text in self.speicher.aktuelle_quelltexte():
                if name not in self.regeln:
                    try:
                        self.regeln_laden(text)
                    except Exception as f:
                        self.log.schreibe(P.FEHLER_TYP, f"Gespeicherte Regel konnte nicht geladen "
                                                        f"werden: {f}", FEHLER, regel=name)
        for gid in self.reg.geraete:
            await self._abfragen(gid)
        for rz in self.regeln.values():
            self._ausloeser_initialisieren(rz)
        self._gestartet = True
        self._hintergrund.append(asyncio.create_task(self._takt()))
        if self.abfrage_intervall:
            self._hintergrund.append(asyncio.create_task(self._abfrageschleife()))
        art = "SIMULATION" if self.adapter.ist_simulation else "ECHTE GERÄTE"
        self.log.schreibe(P.SYSTEM, f"Engine gestartet – Modus: {art}, {len(self.regeln)} Regeln")

    async def beenden(self):
        for a in self._hintergrund:
            a.cancel()
        for a in self._hintergrund:
            try:
                await a
            except asyncio.CancelledError:
                pass
        self._hintergrund.clear()
        for name in list(self.regeln):
            await self.stoppen(name, "beim Beenden gestoppt")
        await self.adapter.beenden()
        self._gestartet = False
        self.log.schreibe(P.SYSTEM, "Engine beendet")

    @property
    def modus(self) -> str:
        return "SIMULATION" if self.adapter.ist_simulation else "LIVE"

    # ================================================================ Zustände
    def _uebernehmen(self, gid: str, z: GeraeteZustand, typ: str, regel: str = None) -> bool:
        alt = self.zustaende[gid]
        neu_werte = dict(alt.werte)
        neu_werte.update(z.werte)
        geaendert = (alt.online != z.online) or (neu_werte != alt.werte)
        if geaendert or typ == P.ZUSTAND_GELESEN:
            if z.online is False and alt.online is not False:
                self.log.schreibe(typ, f"{self.reg.anzeigename(gid)} ist NICHT erreichbar",
                                  WARNUNG, regel=regel, geraet=gid)
            elif z.online:
                werte = ", ".join(f"{self.reg.eigenschaft(gid, k).name}={self._fmt(gid, k, v)}"
                                  for k, v in z.werte.items() if k in self.reg.get(gid).eigenschaften)
                if typ == P.ZUSTAND_GELESEN or geaendert:
                    self.log.schreibe(typ, f"{self.reg.anzeigename(gid)}: {werte}",
                                      regel=regel, geraet=gid, werte=z.werte)
        alt.online = z.online
        if z.online:
            alt.werte = neu_werte
        alt.zeit = self.uhr.jetzt().isoformat(timespec="seconds")
        return geaendert

    async def _abfragen(self, gid: str, regel: str = None, protokollieren=False) -> Optional[GeraeteZustand]:
        try:
            z = await self.adapter.zustand_lesen(gid)
        except VerbindungsFehler as f:
            self.log.schreibe(P.FEHLER_TYP, f"Abfrage {self.reg.anzeigename(gid)} fehlgeschlagen: "
                                            f"Cloud nicht erreichbar ({f})", WARNUNG, regel=regel, geraet=gid)
            self.zustaende[gid].online = None
            return None
        self._uebernehmen(gid, z, P.ZUSTAND_GELESEN if protokollieren else P.ZUSTAND_GEMELDET, regel)
        return z

    async def _bei_ereignis(self, gid: str, z: GeraeteZustand):
        if gid not in self.zustaende:
            return
        if self._uebernehmen(gid, z, P.ZUSTAND_GEMELDET):
            self._regeln_pruefen(quelle=gid)

    async def _abfrageschleife(self):
        while True:
            await self.uhr.schlafe(self.abfrage_intervall)
            for gid in self.reg.geraete:
                vorher = (self.zustaende[gid].online, dict(self.zustaende[gid].werte))
                await self._abfragen(gid)
                if vorher != (self.zustaende[gid].online, self.zustaende[gid].werte):
                    self._regeln_pruefen(quelle=gid)

    def _cache_wert(self, gid, eig):
        z = self.zustaende.get(gid)
        if z is None or not z.online or eig not in z.werte:
            return None
        return z.werte[eig]

    def _fmt(self, gid, eig, wert) -> str:
        e = self.reg.eigenschaft(gid, eig)
        if isinstance(wert, (int, float)) and not isinstance(wert, bool):
            return f"{wert:g} {e.einheit}".strip() if e.einheit else f"{wert:g}"
        return str(wert)

    # ================================================================ Bedingungen
    def _bewerte(self, b, werte_von, ctx: Optional[_Ausfuehrung] = None) -> Optional[bool]:
        """Dreiwertige Logik: True, False oder None (= unklar)."""
        if isinstance(b, Vergleich):
            ist = werte_von(b.geraet, b.eigenschaft)
            if ist is None:
                return None
            soll = b.wert
            if soll == GEMERKT:
                soll = self.gemerkt.get(f"{b.geraet}.{b.eigenschaft}")
                if soll is None:
                    return None
            e = self.reg.eigenschaft(b.geraet, b.eigenschaft)
            if e.typ == "zustand":
                gleich = str(ist).upper() == str(soll).upper()
                return gleich if b.operator == "=" else not gleich
            try:
                ist, soll = float(ist), float(soll)
            except (TypeError, ValueError):
                return None
            tol = e.toleranz
            return {"=": abs(ist - soll) <= tol, "!=": abs(ist - soll) > tol,
                    "<": ist < soll, ">": ist > soll,
                    "<=": ist <= soll + tol, ">=": ist >= soll - tol}[b.operator]
        if isinstance(b, Erreichbar):
            if b.geraet is None:
                offline = any(z.online is False for z in self.zustaende.values())
                return offline if not b.erwartet else not offline
            online = self.zustaende[b.geraet].online
            if online is None:
                return None
            return online if b.erwartet else not online
        if isinstance(b, Ergebnis):
            if ctx is None:
                return None
            return ctx.letzte_pruefung == b.wert
        if isinstance(b, Und):
            werte = [self._bewerte(t, werte_von, ctx) for t in b.teile]
            if False in werte:
                return False
            return None if None in werte else True
        if isinstance(b, Oder):
            werte = [self._bewerte(t, werte_von, ctx) for t in b.teile]
            if True in werte:
                return True
            return None if None in werte else False
        if isinstance(b, Nicht):
            v = self._bewerte(b.teil, werte_von, ctx)
            return None if v is None else not v
        raise TypeError(f"Unbekannte Bedingung {b!r}")

    # ================================================================ Auslöser
    def _ist_irgendein_offline(self, rz: RegelZustand) -> bool:
        a = rz.regel.ausloeser
        return isinstance(a, Erreichbar) and a.geraet is None and not a.erwartet

    def _offline_menge(self) -> frozenset:
        return frozenset(g for g, z in self.zustaende.items() if z.online is False)

    def _ausloeser_initialisieren(self, rz: RegelZustand):
        """Aktuellen Zustand übernehmen, OHNE auszulösen (sicherer Start)."""
        v = self._bewerte(rz.regel.ausloeser, self._cache_wert)
        rz.vorher = v
        rz.offline_vorher = self._offline_menge()
        rz.seit = self.uhr.sekunden() if v else None
        rz.fuer_ausgeloest = bool(v)
        if v and self._gestartet is False:
            self.log.schreibe(P.SYSTEM, "Auslöser ist beim Start bereits erfüllt – wird aus "
                                        "Sicherheitsgründen nicht automatisch ausgeführt",
                              regel=rz.regel.name)

    def _regeln_pruefen(self, quelle: Optional[str] = None):
        for rz in self.regeln.values():
            r = rz.regel
            v = self._bewerte(r.ausloeser, self._cache_wert)
            feuern, ausloeser_geraet = False, quelle
            if self._ist_irgendein_offline(rz):
                jetzt = self._offline_menge()
                neu = jetzt - rz.offline_vorher
                rz.offline_vorher = jetzt
                if neu:
                    feuern, ausloeser_geraet = True, sorted(neu)[0]
            elif r.fuer_sekunden:
                if v is True and rz.vorher is not True:
                    rz.seit, rz.fuer_ausgeloest = self.uhr.sekunden(), False
                elif v is not True:
                    rz.seit, rz.fuer_ausgeloest = None, False
            else:
                feuern = v is True and rz.vorher is not True
            rz.vorher = v
            if feuern and rz.status == AKTIV:
                self._starten(rz, ausloeser_geraet)

    async def _takt(self):
        """Überwacht FÜR-Bedingungen (jede virtuelle Sekunde)."""
        while True:
            await self.uhr.schlafe(1.0)
            jetzt = self.uhr.sekunden()
            for rz in self.regeln.values():
                r = rz.regel
                if not r.fuer_sekunden or rz.seit is None or rz.fuer_ausgeloest:
                    continue
                if self._bewerte(r.ausloeser, self._cache_wert) is not True:
                    rz.seit = None
                    continue
                if jetzt - rz.seit >= r.fuer_sekunden:
                    rz.fuer_ausgeloest = True
                    if rz.status == AKTIV:
                        self._starten(rz, None)

    def _im_zeitfenster(self, r: Regel) -> bool:
        if not r.zeitfenster:
            return True
        von, bis = (dtime(*map(int, t.split(":"))) for t in r.zeitfenster)
        jetzt = self.uhr.jetzt().time()
        if von <= bis:
            return von <= jetzt < bis
        return jetzt >= von or jetzt < bis          # über Mitternacht

    def _starten(self, rz: RegelZustand, quelle: Optional[str], manuell: bool = False) -> bool:
        r = rz.regel
        if rz.laeuft:
            self.log.schreibe(P.REGEL_UEBERSPRUNGEN, "Läuft bereits – erneute Auslösung ignoriert", regel=r.name)
            return False
        if manuell and rz.status == DEAKTIVIERT:
            self.log.schreibe(P.REGEL_UEBERSPRUNGEN, "Regel ist deaktiviert", WARNUNG, regel=r.name)
            return False
        if not manuell:
            if not self._im_zeitfenster(r):
                self.log.schreibe(P.REGEL_UEBERSPRUNGEN,
                                  f"Außerhalb ZEITFENSTER {r.zeitfenster[0]}–{r.zeitfenster[1]}", regel=r.name)
                return False
            jetzt = self.uhr.sekunden()
            if rz.letzter_start is not None and jetzt - rz.letzter_start < self.abklingzeit:
                self.log.schreibe(P.REGEL_UEBERSPRUNGEN, "Zu schnell erneut ausgelöst – ignoriert "
                                                         "(Schutz vor Schleifen)", WARNUNG, regel=r.name)
                return False
        if r.nur_wenn is not None and self._bewerte(r.nur_wenn, self._cache_wert) is not True:
            self.log.schreibe(P.REGEL_UEBERSPRUNGEN, "NUR WENN-Bedingung nicht erfüllt", regel=r.name)
            return False
        trocken = (not self.adapter.ist_simulation) and not rz.freigegeben
        rz.letzter_start = self.uhr.sekunden()
        rz.aufgabe = asyncio.create_task(self._ausfuehren(rz, quelle, trocken, manuell))
        if self.speicher:
            self.speicher.laufend_setzen([n for n, x in self.regeln.items() if x.laeuft or x is rz])
        return True

    # ================================================================ Ausführung
    async def _ausfuehren(self, rz: RegelZustand, quelle, trocken: bool, manuell: bool):
        r = rz.regel
        variablen = {"regel": r.name, "geraet": self.reg.anzeigename(quelle) if quelle else "",
                     "zeit": self.uhr.jetzt().strftime("%H:%M")}
        ctx = _Ausfuehrung(rz, trocken, variablen)
        art = "manuell" if manuell else "Auslöser"
        zusatz = " – TROCKENLAUF (nicht freigegeben, es wird nichts geschaltet)" if trocken else ""
        self.log.schreibe(P.REGEL_START, f"Start ({art}){zusatz}", regel=r.name)
        abschluss = "beendet"
        try:
            await asyncio.wait_for(self._block(r.aktionen, ctx), timeout=self.uhr.echt(r.max_laufzeit))
        except _StoppSignal:
            abschluss = "durch STOPPE beendet"
        except asyncio.TimeoutError:
            ctx.stufe_anheben(FEHLER)
            abschluss = f"abgebrochen: maximale Laufzeit ({r.max_laufzeit:g} s) überschritten"
            rz.letzte_meldung = "Maximale Laufzeit überschritten"
        except asyncio.CancelledError:
            ctx.stufe_anheben(WARNUNG)
            abschluss = "abgebrochen (gestoppt)"
            rz.letzte_meldung = "Gestoppt"
        except Exception as f:                       # Programmfehler: Regel sicher beenden
            ctx.stufe_anheben(FEHLER)
            abschluss = f"abgebrochen wegen internem Fehler: {f}"
        finally:
            for k in ctx.sperren:
                if self.sperren.get(k) == r.name:
                    del self.sperren[k]
            rz.letzte_ausfuehrung = self.uhr.jetzt().isoformat(timespec="seconds")
            rz.letztes_ergebnis = {INFO: AMPEL_OK, WARNUNG: AMPEL_WARNUNG, FEHLER: AMPEL_FEHLER}[ctx.stufe]
            self.log.schreibe(P.REGEL_ENDE, f"Ende – {abschluss} (Ergebnis: {rz.letztes_ergebnis}, "
                                            f"{ctx.befehle} Befehl(e) gesendet)",
                              ctx.stufe, regel=r.name)
            if self.speicher:
                self.speicher.laufend_setzen([n for n, x in self.regeln.items()
                                              if x is not rz and x.laeuft])

    async def _block(self, aktionen, ctx):
        for a in aktionen:
            await self._aktion(a, ctx)

    def _text(self, text: str, ctx) -> str:
        try:
            return text.format(**ctx.variablen)
        except (KeyError, IndexError, ValueError):
            return text

    async def _aktion(self, a, ctx: _Ausfuehrung):
        name = ctx.rz.regel.name
        if isinstance(a, Setze):
            await self._setze(a, ctx)
        elif isinstance(a, Merke):
            z = await self._abfragen(a.geraet, name, protokollieren=True)
            wert = z.werte.get(a.eigenschaft) if z and z.online else None
            if wert is None:
                self.log.schreibe(P.PROTOKOLL, f"MERKE: {self.reg.anzeigename(a.geraet, a.eigenschaft)} "
                                               f"nicht lesbar – alter gemerkter Wert bleibt", WARNUNG, regel=name)
                ctx.stufe_anheben(WARNUNG)
                return
            schluessel = f"{a.geraet}.{a.eigenschaft}"
            self.gemerkt[schluessel] = wert
            if self.speicher:
                self.speicher.merken(schluessel, wert)
            self.log.schreibe(P.PROTOKOLL, f"Gemerkt: {self.reg.anzeigename(a.geraet, a.eigenschaft)} = "
                                           f"{self._fmt(a.geraet, a.eigenschaft, wert)}", regel=name)
        elif isinstance(a, Warte):
            await self.uhr.schlafe(a.sekunden)
        elif isinstance(a, Pruefe):
            await self._pruefe(a, ctx)
        elif isinstance(a, Wenn):
            v = self._bewerte(a.bedingung, self._cache_wert, ctx)
            await self._block(a.dann if v is True else a.sonst, ctx)
        elif isinstance(a, Wiederhole):
            await self._wiederhole(a, ctx)
        elif isinstance(a, Solange):
            for n in range(1, a.max_durchlaeufe + 1):
                werte = await self._frisch_lesen(a.bedingung, ctx)
                v = self._bewerte(a.bedingung, lambda g, e: werte.get((g, e)), ctx)
                if v is None:
                    self.log.schreibe(P.WIEDERHOLUNG, "SOLANGE: Zustand unklar – abgebrochen", WARNUNG, regel=name)
                    ctx.stufe_anheben(WARNUNG)
                    return
                if not v:
                    return
                await self._block(a.aktionen, ctx)
            self.log.schreibe(P.WIEDERHOLUNG, f"SOLANGE: Grenze von {a.max_durchlaeufe} Durchläufen "
                                              f"erreicht", WARNUNG, regel=name)
            ctx.stufe_anheben(WARNUNG)
        elif isinstance(a, Melde):
            text = self._text(a.text, ctx)
            ctx.stufe_anheben(a.stufe)
            ctx.rz.letzte_meldung = text
            self.log.schreibe(P.MELDUNG, text, a.stufe, regel=name)
            for kanal in self.meldungs_kanaele:
                try:
                    await kanal(name, a.stufe, text)
                except Exception as f:
                    self.log.schreibe(P.FEHLER_TYP, f"Meldung konnte nicht zugestellt werden: {f}",
                                      WARNUNG, regel=name)
        elif isinstance(a, Protokolliere):
            text = self._text(a.text, ctx)
            if a.text.strip().upper() == "FEHLER":
                stufe = FEHLER
                text = f"Fehler in Regel „{name}“ (letzte Prüfung: {ctx.letzte_pruefung or 'keine'})"
            else:
                stufe = a.stufe
            ctx.stufe_anheben(stufe)
            self.log.schreibe(P.PROTOKOLL, text, stufe, regel=name)
        elif isinstance(a, Stoppe):
            raise _StoppSignal()
        else:
            raise TypeError(f"Unbekannte Aktion {a!r}")

    # ---------------------------------------------------------------- SETZE
    def _limit_frei(self) -> bool:
        jetzt = self.uhr.sekunden()
        while self._befehlszeiten and jetzt - self._befehlszeiten[0] > 60:
            self._befehlszeiten.popleft()
        return len(self._befehlszeiten) < self.max_befehle_pro_minute

    async def _setze(self, a: Setze, ctx: _Ausfuehrung):
        name = ctx.rz.regel.name
        ziel = self.reg.anzeigename(a.geraet, a.eigenschaft)
        schluessel = f"{a.geraet}.{a.eigenschaft}"

        def nicht_gesendet(grund: str, stufe=FEHLER):
            ctx.letzte_pruefung = UNKLAR
            ctx.stufe_anheben(stufe)
            self.log.schreibe(P.BEFEHL_NICHT_GESENDET, f"{ziel}: {grund}", stufe, regel=name, geraet=a.geraet)

        wert = a.wert
        if a.gemerkt:
            wert = self.gemerkt.get(schluessel)
            if wert is None:
                return nicht_gesendet("kein gemerkter Wert vorhanden – nichts wiederhergestellt", WARNUNG)

        # Konflikt mit anderer laufender Regel?
        besitzer = self.sperren.get(schluessel)
        if besitzer and besitzer != name:
            anderer = self.regeln.get(besitzer)
            if anderer and anderer.regel.sicherheitsrelevant and not ctx.rz.regel.sicherheitsrelevant:
                self.log.schreibe(P.KONFLIKT, f"{ziel} wird gerade von der sicherheitsrelevanten Regel "
                                              f"„{besitzer}“ gesteuert – Befehl verworfen", WARNUNG, regel=name)
                return nicht_gesendet("Konflikt mit sicherheitsrelevanter Regel", WARNUNG)
            self.log.schreibe(P.KONFLIKT, f"{ziel}: neuere Auslösung hat Vorrang – „{besitzer}“ wird "
                                          f"gestoppt", WARNUNG, regel=name)
            if anderer:
                await self.stoppen(besitzer, f"wegen Vorrang von „{name}“ gestoppt")
        self.sperren[schluessel] = name
        ctx.sperren.add(schluessel)

        if self.zustaende[a.geraet].online is False:
            return nicht_gesendet("Gerät nicht erreichbar – Befehl wird nicht blind gesendet")
        if ctx.trockenlauf:
            ctx.letzte_pruefung = None
            self.log.schreibe(P.TROCKENLAUF, f"Würde senden: {ziel} = {self._fmt(a.geraet, a.eigenschaft, wert)}",
                              regel=name, geraet=a.geraet)
            return
        if not self._limit_frei():
            return nicht_gesendet(f"Befehlslimit erreicht ({self.max_befehle_pro_minute} pro Minute) – "
                                  f"Schutz vor Fehlerschleifen")

        self._befehlszeiten.append(self.uhr.sekunden())
        ctx.befehle += 1
        ctx.letzte_pruefung = None          # neuer Befehl: noch nichts bestätigt
        self.log.schreibe(P.BEFEHL_GESENDET, f"{ziel} = {self._fmt(a.geraet, a.eigenschaft, wert)}",
                          regel=name, geraet=a.geraet, eigenschaft=a.eigenschaft, wert=wert)
        try:
            antwort = await self.adapter.befehl_senden(a.geraet, a.eigenschaft, wert)
        except VerbindungsFehler as f:
            ctx.letzte_pruefung = UNKLAR
            ctx.stufe_anheben(FEHLER)
            self.log.schreibe(P.FEHLER_TYP, f"{ziel}: Cloud nicht erreichbar ({f}) – kein weiterer "
                                            f"Versuch ohne Prüfung", FEHLER, regel=name, geraet=a.geraet)
            return
        if antwort.angenommen:
            self.log.schreibe(P.BEFEHL_ANGENOMMEN, f"{ziel}: Befehl angenommen – noch NICHT am Gerät bestätigt",
                              regel=name, geraet=a.geraet)
        else:
            ctx.letzte_pruefung = NICHT_ERREICHT
            ctx.stufe_anheben(WARNUNG)
            self.log.schreibe(P.BEFEHL_ABGELEHNT, f"{ziel}: Befehl abgelehnt ({antwort.meldung})",
                              WARNUNG, regel=name, geraet=a.geraet)

    # ---------------------------------------------------------------- PRÜFE
    async def _frisch_lesen(self, bedingung, ctx) -> dict:
        werte = {}
        for gid in dict.fromkeys(geraete_in(bedingung)):
            z = await self._abfragen(gid, ctx.rz.regel.name, protokollieren=True)
            if z and z.online:
                for k, v in z.werte.items():
                    werte[(gid, k)] = v
        return werte

    async def _pruefe(self, a: Pruefe, ctx: _Ausfuehrung):
        werte = await self._frisch_lesen(a.bedingung, ctx)
        v = self._bewerte(a.bedingung, lambda g, e: werte.get((g, e)), ctx)
        ergebnis = ERREICHT if v is True else NICHT_ERREICHT if v is False else UNKLAR
        ctx.letzte_pruefung = ergebnis
        ctx.pruefungen += 1
        beschreibung = self._pruef_text(a.bedingung, werte)
        stufe = INFO if ergebnis == ERREICHT else WARNUNG
        text = {ERREICHT: "BESTÄTIGT", NICHT_ERREICHT: "NICHT bestätigt", UNKLAR: "UNKLAR (keine Daten)"}[ergebnis]
        self.log.schreibe(P.PRUEFUNG, f"{text}: {beschreibung}", stufe, regel=ctx.rz.regel.name,
                          ergebnis=ergebnis)

    def _pruef_text(self, b, werte) -> str:
        if isinstance(b, Vergleich):
            ist = werte.get((b.geraet, b.eigenschaft))
            soll = self.gemerkt.get(f"{b.geraet}.{b.eigenschaft}") if b.wert == GEMERKT else b.wert
            ist_t = self._fmt(b.geraet, b.eigenschaft, ist) if ist is not None else "unbekannt"
            soll_t = self._fmt(b.geraet, b.eigenschaft, soll) if soll is not None else "unbekannt"
            return f"{self.reg.anzeigename(b.geraet, b.eigenschaft)} ist {ist_t} (erwartet {b.operator} {soll_t})"
        if isinstance(b, (Und, Oder)):
            return "; ".join(self._pruef_text(t, werte) for t in b.teile)
        if isinstance(b, Nicht):
            return "NICHT (" + self._pruef_text(b.teil, werte) + ")"
        if isinstance(b, Erreichbar):
            return f"Erreichbarkeit {self.reg.anzeigename(b.geraet) if b.geraet else 'aller Geräte'}"
        return str(b)

    # ---------------------------------------------------------------- WIEDERHOLE
    async def _wiederhole(self, a: Wiederhole, ctx: _Ausfuehrung):
        name = ctx.rz.regel.name
        mit_pruefung = enthaelt_pruefe(a.aktionen)
        for n in range(1, a.max_versuche + 1):
            self.log.schreibe(P.WIEDERHOLUNG, f"Versuch {n} von {a.max_versuche}", regel=name)
            vorher = ctx.pruefungen
            await self._block(a.aktionen, ctx)
            if ctx.letzte_pruefung == UNKLAR:
                ctx.stufe_anheben(WARNUNG)
                self.log.schreibe(P.WIEDERHOLUNG, "Zustand unklar – weitere Versuche abgebrochen, "
                                                  "um nicht blind zu schalten", WARNUNG, regel=name)
                return
            if mit_pruefung and ctx.pruefungen > vorher and ctx.letzte_pruefung == ERREICHT:
                self.log.schreibe(P.WIEDERHOLUNG, f"Erreicht nach Versuch {n} – keine weiteren Versuche",
                                  regel=name)
                return
        if mit_pruefung:
            self.log.schreibe(P.WIEDERHOLUNG, f"Maximale Anzahl von {a.max_versuche} Versuchen erreicht",
                              WARNUNG, regel=name)

    # ================================================================ Dashboard-Daten
    def status(self, protokoll_anzahl: int = 50) -> dict:
        geraete = []
        for gid, g in self.reg.geraete.items():
            z = self.zustaende[gid]
            geraete.append({
                "id": gid, "name": g.name, "typ": g.typ, "raum": g.raum,
                "online": z.online, "zuletzt": z.zeit,
                "werte": {e.name: {"wert": z.werte.get(k), "einheit": e.einheit}
                          for k, e in g.eigenschaften.items()},
            })
        regeln = []
        for name, rz in self.regeln.items():
            regeln.append({
                "name": name, "status": rz.status, "laeuft": rz.laeuft,
                "freigegeben": rz.freigegeben, "version": rz.version,
                "sicherheitsrelevant": rz.regel.sicherheitsrelevant,
                "letzte_ausfuehrung": rz.letzte_ausfuehrung,
                "ampel": rz.letztes_ergebnis, "letzte_meldung": rz.letzte_meldung,
                "hinweise": rz.regel.hinweise, "quelltext": rz.regel.quelltext,
            })
        return {"modus": self.modus, "zeit": self.uhr.jetzt().isoformat(timespec="seconds"),
                "geraete": geraete, "regeln": regeln, "konflikte": self.konflikte(),
                "protokoll": self.log.letzte(protokoll_anzahl)}
