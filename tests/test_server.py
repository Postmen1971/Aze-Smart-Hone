"""Tests für den Dashboard-Webserver (echte HTTP-Anfragen auf einen freien Port)."""
import asyncio
import json

from aze.server import WebServer
from hilfen import FENSTER_REGEL, ausfuehren, aufbau, warte_bis_fertig


async def http(port, methode, pfad, daten=None, pin=None):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    koerper = json.dumps(daten).encode() if daten is not None else b""
    kopf = f"{methode} {pfad} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(koerper)}\r\n"
    if pin:
        kopf += f"X-AZE-PIN: {pin}\r\n"
    w.write((kopf + "\r\n").encode() + koerper)
    await w.drain()
    antwort = await r.read()
    w.close()
    kopfteil, _, inhalt = antwort.partition(b"\r\n\r\n")
    status = int(kopfteil.split()[1])
    if b"application/json" in kopfteil:
        return status, json.loads(inhalt)
    return status, inhalt


async def mit_server(test, pin=None, host="127.0.0.1"):
    engine, sim, uhr = aufbau(FENSTER_REGEL)
    await engine.starten()
    web = WebServer(engine, host=host, port=0, pin=pin)
    await web.starten()
    try:
        await test(engine, sim, uhr, web)
    finally:
        await web.beenden()
        await engine.beenden()


def test_dashboard_und_status():
    async def t(engine, sim, uhr, web):
        status, html = await http(web.port, "GET", "/")
        assert status == 200 and b"AZE" in html
        status, s = await http(web.port, "GET", "/api/status")
        assert status == 200 and s["modus"] == "SIMULATION" and s["simulation_steuerbar"]
        assert {g["id"] for g in s["geraete"]} >= {"fenster_wz", "thermo_wz"}
    ausfuehren(mit_server(t))


def test_simulationstaste_loest_regel_aus():
    async def t(engine, sim, uhr, web):
        status, _ = await http(web.port, "POST", "/api/sim",
                               {"geraet": "fenster_wz", "eigenschaft": "zustand", "wert": "OFFEN"})
        assert status == 200
        await warte_bis_fertig(engine, "Fenster offen")
        _, s = await http(web.port, "GET", "/api/status")
        regel = next(r for r in s["regeln"] if r["name"] == "Fenster offen")
        assert regel["ampel"] == "OK"
    ausfuehren(mit_server(t))


def test_regel_steuern_ueber_api():
    async def t(engine, sim, uhr, web):
        status, _ = await http(web.port, "POST", "/api/regel/Fenster%20offen/pausieren", {})
        assert status == 200 and engine.regeln["Fenster offen"].status == "pausiert"
        status, j = await http(web.port, "POST", "/api/regel/Fenster%20offen/start", {})
        assert status == 200 and j["ok"]
        await warte_bis_fertig(engine, "Fenster offen")
        status, _ = await http(web.port, "POST", "/api/regel/Gibts%20nicht/start", {})
        assert status == 404
    ausfuehren(mit_server(t))


def test_editor_pruefen_und_speichern():
    async def t(engine, sim, uhr, web):
        status, j = await http(web.port, "POST", "/api/regeln/pruefen",
                               {"text": 'REGEL "x"\nWENN Fensterkontakt Bad = OFFEN\nDANN STOPPE\nENDE'})
        assert status == 400 and j["zeile"] == 2 and "Unbekanntes Gerät" in j["fehler"]
        neu = FENSTER_REGEL.replace("WARTE 7 Sekunden", "WARTE 8 Sekunden")
        status, j = await http(web.port, "POST", "/api/regeln/speichern", {"text": neu})
        assert status == 200 and j["regeln"] == ["Fenster offen"]
        assert engine.regeln["Fenster offen"].regel.aktionen[1].sekunden == 8
    ausfuehren(mit_server(t))


def test_notstopp():
    async def t(engine, sim, uhr, web):
        sim.verhalten["thermo_wz"].ignoriere_befehle = 99
        await sim.extern_setzen("fenster_wz", "zustand", "OFFEN")
        await uhr.schlafe(2)
        assert engine.regeln["Fenster offen"].laeuft
        status, _ = await http(web.port, "POST", "/api/notstopp", {})
        assert status == 200
        assert not engine.regeln["Fenster offen"].laeuft
        assert engine.regeln["Fenster offen"].status == "pausiert"
    ausfuehren(mit_server(t))


def test_pin_schutz():
    async def t(engine, sim, uhr, web):
        status, _ = await http(web.port, "GET", "/api/status")
        assert status == 200                                   # lesen geht ohne PIN
        status, _ = await http(web.port, "POST", "/api/notstopp", {})
        assert status == 401
        status, _ = await http(web.port, "POST", "/api/notstopp", {}, pin="0000")
        assert status == 401
        status, _ = await http(web.port, "POST", "/api/notstopp", {}, pin="4711")
        assert status == 200
    ausfuehren(mit_server(t, pin="4711"))


def test_heimnetz_erzwingt_pin():
    engine, _, _ = aufbau(None)
    web = WebServer(engine, host="0.0.0.0", port=0)
    assert web.pin and len(web.pin) == 6


def test_ungueltige_anfragen():
    async def t(engine, sim, uhr, web):
        status, _ = await http(web.port, "GET", "/geheim")
        assert status == 404
        status, _ = await http(web.port, "POST", "/api/sim", {"geraet": "gibts_nicht", "offline": True})
        assert status == 404
        status, _ = await http(web.port, "DELETE", "/api/status")
        assert status == 405
    ausfuehren(mit_server(t))
