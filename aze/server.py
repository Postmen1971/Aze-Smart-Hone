"""Kleiner Webserver für das Dashboard (nur Python-Standardbibliothek).

Das Dashboard ist nur die Bedienoberfläche. Die Engine läuft auch ohne
geöffnetes Dashboard weiter.

Schutz: Ist der Server im Heimnetz erreichbar (host != 127.0.0.1), ist eine
PIN Pflicht. Ohne PIN darf man nur lesen, nichts steuern.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import secrets
from pathlib import Path
from typing import Optional
from urllib.parse import unquote

from .aal import AALFehler, parse
from .adapter.simulation import SimulationsAdapter
from .engine import Engine

WEB = Path(__file__).resolve().parent / "web"
MAX_KOERPER = 64 * 1024
LOKAL = {"127.0.0.1", "localhost", "::1"}


class _Antwort(Exception):
    def __init__(self, status: int, daten):
        self.status, self.daten = status, daten


def _fehler(status: int, text: str):
    return _Antwort(status, {"fehler": text})


class WebServer:
    def __init__(self, engine: Engine, host: str = "127.0.0.1", port: int = 8080,
                 pin: Optional[str] = None):
        self.engine = engine
        self.host, self.port = host, port
        if host not in LOKAL and not pin:
            pin = f"{secrets.randbelow(10**6):06d}"
        self.pin = pin
        self._server: Optional[asyncio.base_events.Server] = None

    @property
    def sim(self) -> Optional[SimulationsAdapter]:
        a = self.engine.adapter
        return a if isinstance(a, SimulationsAdapter) and a.ist_simulation else None

    async def starten(self):
        self._server = await asyncio.start_server(self._verbindung, self.host, self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def beenden(self):
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    # ------------------------------------------------------------ HTTP
    async def _verbindung(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            status, kopf, inhalt = await asyncio.wait_for(self._bearbeiten(reader), timeout=15)
        except asyncio.TimeoutError:
            status, kopf, inhalt = 408, "application/json", b'{"fehler":"Zeit\\u00fcberschreitung"}'
        except Exception:   # nie den Server abstürzen lassen
            status, kopf, inhalt = 500, "application/json", b'{"fehler":"Interner Fehler"}'
        texte = {200: "OK", 204: "No Content", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
                 404: "Not Found", 405: "Method Not Allowed", 408: "Request Timeout",
                 409: "Conflict", 413: "Payload Too Large", 500: "Internal Server Error"}
        kopfzeilen = (f"HTTP/1.1 {status} {texte.get(status, 'OK')}\r\n"
                      f"Content-Type: {kopf}\r\nContent-Length: {len(inhalt)}\r\n"
                      f"Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n"
                      f"Connection: close\r\n\r\n")
        try:
            writer.write(kopfzeilen.encode("latin-1") + inhalt)
            await writer.drain()
        finally:
            writer.close()

    async def _bearbeiten(self, reader):
        anfang = await reader.readline()
        teile = anfang.decode("latin-1").split()
        if len(teile) < 2:
            return 400, "application/json", b'{"fehler":"Ung\\u00fcltige Anfrage"}'
        methode, pfad = teile[0].upper(), teile[1].split("?")[0]
        kopf = {}
        while True:
            zeile = await reader.readline()
            if zeile in (b"\r\n", b"\n", b""):
                break
            k, _, v = zeile.decode("latin-1").partition(":")
            kopf[k.strip().lower()] = v.strip()
        laenge = int(kopf.get("content-length", "0") or 0)
        if laenge > MAX_KOERPER:
            return 413, "application/json", b'{"fehler":"Anfrage zu gro\\u00df"}'
        koerper = await reader.readexactly(laenge) if laenge else b""

        if methode == "GET" and pfad == "/favicon.ico":
            return 204, "image/x-icon", b""
        if methode == "GET" and pfad in ("/", "/index.html"):
            return 200, "text/html; charset=utf-8", (WEB / "dashboard.html").read_bytes()
        try:
            daten = await self._api(methode, pfad, kopf, koerper)
            status = 200
        except _Antwort as a:
            status, daten = a.status, a.daten
        return status, "application/json; charset=utf-8", json.dumps(
            daten, ensure_ascii=False, default=str).encode("utf-8")

    # ------------------------------------------------------------ API
    def _pin_pruefen(self, kopf):
        if not self.pin:
            return
        gesendet = kopf.get("x-aze-pin", "")
        if not hmac.compare_digest(gesendet.encode(), self.pin.encode()):
            raise _fehler(401, "PIN falsch oder fehlt")

    async def _api(self, methode, pfad, kopf, koerper):
        e = self.engine
        if methode == "GET" and pfad == "/api/status":
            s = e.status(protokoll_anzahl=150)
            s["simulation_steuerbar"] = self.sim is not None
            s["pin_noetig"] = bool(self.pin)
            return s
        if methode == "GET" and pfad == "/api/regeln/versionen":
            sp = e.speicher
            return {n: sp.versionen(n) if sp else [] for n in e.regeln}
        if methode != "POST":
            raise _fehler(404 if methode == "GET" else 405, "Unbekannte Adresse")

        self._pin_pruefen(kopf)
        try:
            daten = json.loads(koerper or b"{}")
        except json.JSONDecodeError:
            raise _fehler(400, "Ungültiges JSON")
        if not isinstance(daten, dict):
            raise _fehler(400, "JSON-Objekt erwartet")

        if pfad == "/api/pin":
            return {"ok": True}
        if pfad == "/api/notstopp":
            await e.alle_stoppen()
            for name in e.regeln:
                e.pausieren(name)
            return {"ok": True, "meldung": "Alle Regeln gestoppt und pausiert"}
        if pfad.startswith("/api/regel/"):
            rest = pfad[len("/api/regel/"):]
            name, _, aktion = rest.rpartition("/")
            name = unquote(name)
            if name not in e.regeln:
                raise _fehler(404, f"Regel „{name}“ gibt es nicht")
            try:
                if aktion == "start":
                    ok = await e.manuell_starten(name)
                    return {"ok": ok, "meldung": "Gestartet" if ok else "Nicht gestartet – siehe Protokoll"}
                if aktion == "pausieren":
                    e.pausieren(name)
                elif aktion == "aktivieren":
                    e.aktivieren(name)
                elif aktion == "deaktivieren":
                    e.deaktivieren(name)
                elif aktion == "stoppen":
                    await e.stoppen(name)
                elif aktion == "freigeben":
                    e.freigeben(name, sicherheitsrelevant_bestaetigt=bool(daten.get("bestaetigt")))
                elif aktion == "freigabe_entziehen":
                    e.freigabe_entziehen(name)
                else:
                    raise _fehler(404, f"Unbekannte Aktion „{aktion}“")
            except PermissionError as f:
                raise _fehler(403, str(f))
            return {"ok": True}
        if pfad in ("/api/regeln/pruefen", "/api/regeln/speichern"):
            text = daten.get("text", "")
            if not isinstance(text, str) or not text.strip():
                raise _fehler(400, "Kein Regeltext")
            try:
                regeln = parse(text, e.reg)
            except AALFehler as f:
                raise _Antwort(400, {"fehler": f.meldung, "zeile": f.zeile})
            if pfad.endswith("pruefen"):
                return {"ok": True, "regeln": [r.name for r in regeln],
                        "hinweise": [h for r in regeln for h in r.hinweise]}
            try:
                e.regeln_laden(text, kommentar="Dashboard-Editor")
            except RuntimeError as f:
                raise _fehler(409, str(f))
            return {"ok": True, "regeln": [r.name for r in regeln],
                    "versionen": {r.name: e.regeln[r.name].version for r in regeln}}
        if pfad == "/api/sim":
            if self.sim is None:
                raise _fehler(403, "Simulationstasten gibt es nur im Simulationsmodus")
            gid = daten.get("geraet")
            if gid not in e.reg.geraete:
                raise _fehler(404, "Unbekanntes Gerät")
            if "offline" in daten:
                await self.sim.offline_setzen(gid, bool(daten["offline"]))
                return {"ok": True}
            eig = str(daten.get("eigenschaft", "")).lower()
            if eig not in e.reg.get(gid).eigenschaften:
                raise _fehler(404, "Unbekannte Eigenschaft")
            await self.sim.extern_setzen(gid, eig, daten.get("wert"))
            return {"ok": True}
        raise _fehler(404, "Unbekannte Adresse")
