"""Kommandozeile.

  python -m aze pruefe regeln/beispiel.aal          Regeln prüfen
  python -m aze pruefe regeln/beispiel.aal --json   … und als JSON-Modell ausgeben
  python -m aze demo                                Fenster/Thermostat simulieren
  python -m aze demo --stur                         Thermostat ignoriert die ersten 2 Befehle
  python -m aze demo --kaputt                       Thermostat reagiert nie
  python -m aze demo --offline                      Thermostat offline
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from .aal import AALFehler, als_dict, parse
from .adapter import SimulationsAdapter
from .engine import Engine
from .geraete import GeraeteRegister
from .uhr import Uhr

WURZEL = Path(__file__).resolve().parent.parent


def _konfig(pfad):
    return json.loads(Path(pfad).read_text(encoding="utf-8"))


def pruefe(args) -> int:
    reg = GeraeteRegister.aus_dict(_konfig(args.geraete))
    try:
        regeln = parse(Path(args.datei).read_text(encoding="utf-8"), reg)
    except AALFehler as f:
        print(f"FEHLER in {args.datei}, {f}")
        return 1
    if args.json:
        print(json.dumps([als_dict(r) for r in regeln], ensure_ascii=False, indent=2))
        return 0
    for r in regeln:
        print(f"✔ {r.name}  ({len(r.aktionen)} Aktionen, max. Laufzeit {r.max_laufzeit:g} s)")
        for h in r.hinweise:
            print(f"   Hinweis: {h}")
    return 0


async def _demo(args):
    daten = _konfig(args.geraete)
    reg = GeraeteRegister.aus_dict(daten)
    uhr = Uhr(faktor=args.zeitraffer)
    sim = SimulationsAdapter.aus_konfiguration(reg, daten, uhr)
    if args.stur:
        sim.verhalten["thermo_wz"].ignoriere_befehle = 2
    if args.kaputt:
        sim.verhalten["thermo_wz"].ignoriere_befehle = 99
    if args.offline:
        sim.verhalten["thermo_wz"].offline = True
    engine = Engine(reg, sim, uhr=uhr)
    engine.log.zuhoerer.append(lambda e: print(engine.log.als_text([e]), flush=True))
    engine.regeln_laden(Path(args.regeln).read_text(encoding="utf-8"))
    await engine.starten()
    print("\n>>> Simulation: Fenster im Wohnzimmer wird GEÖFFNET\n")
    await sim.extern_setzen("fenster_wz", "zustand", "OFFEN")
    await uhr.schlafe(70)
    print("\n>>> Simulation: Fenster im Wohnzimmer wird GESCHLOSSEN\n")
    await sim.extern_setzen("fenster_wz", "zustand", "GESCHLOSSEN")
    await uhr.schlafe(20)
    await engine.beenden()
    print("\nStatus der Regeln:")
    for r in engine.status()["regeln"]:
        print(f"  {r['ampel'] or '—':8} {r['name']}  – {r['letzte_meldung'] or ''}")


async def _server(args):
    from .protokoll import Protokoll
    from .server import WebServer
    from .speicher import Speicher

    daten_ordner = Path(args.daten)
    if args.tuya:
        from .adapter.tuya import TuyaClient, TuyaCloudAdapter, TuyaZugang
        geraete_datei = Path(args.geraete)
        if geraete_datei.name == "geraete.beispiel.json":
            print("Für --tuya wird eine eigene Gerätedatei gebraucht, z. B. --geraete config/geraete.json\n"
                  "(Vorschlag erzeugen mit: python -m aze tuya-inventar)")
            return
        reg = GeraeteRegister.aus_datei(geraete_datei)
        adapter = TuyaCloudAdapter(TuyaClient(TuyaZugang.laden()), reg)
        uhr = Uhr()
        intervall = max(15.0, args.abfrage)
        daten_ordner = daten_ordner / "tuya"
    else:
        daten = _konfig(args.geraete)
        reg = GeraeteRegister.aus_dict(daten)
        uhr = Uhr(faktor=args.zeitraffer)
        adapter = SimulationsAdapter.aus_konfiguration(reg, daten, uhr)
        intervall = None
        daten_ordner = daten_ordner / "simulation"
    speicher = Speicher(daten_ordner)
    log = Protokoll(daten_ordner / "protokoll.jsonl", zeitgeber=uhr.jetzt)
    engine = Engine(reg, adapter, protokoll=log, uhr=uhr, speicher=speicher,
                    abfrage_intervall=intervall)
    if not speicher.aktuelle_quelltexte():
        engine.regeln_laden(Path(args.regeln).read_text(encoding="utf-8"), kommentar="Beispielregeln")
    await engine.starten()
    web = WebServer(engine, args.host, args.port, pin=os.environ.get("AZE_PIN"))
    await web.starten()
    print(f"\nAZE Smart Home läuft – Modus: {engine.modus}")
    print(f"Dashboard: http://{'IP-DIESES-RECHNERS' if args.host == '0.0.0.0' else args.host}:{web.port}/")
    if web.pin:
        print(f"PIN zum Steuern: {web.pin}")
    print("Beenden mit Strg+C\n")
    try:
        await asyncio.Event().wait()
    finally:
        await web.beenden()
        await engine.beenden()


async def _tuya_inventar(args):
    from .adapter.tuya import TuyaClient, TuyaZugang, inventar, inventar_text
    client = TuyaClient(TuyaZugang.laden())
    inv = await inventar(client)
    ziel = Path(args.daten)
    ziel.mkdir(parents=True, exist_ok=True)
    (ziel / "tuya-inventar.json").write_text(json.dumps(inv, ensure_ascii=False, indent=2), encoding="utf-8")
    print(inventar_text(inv))
    print(f"Gespeichert in {ziel / 'tuya-inventar.json'} (ohne local_key und andere Geheimnisse).")
    print(f"{client.anfragen} Anfragen an Tuya gesendet. Es wurde NICHTS geschaltet.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m aze", description="AZE Smart Home")
    ap.add_argument("--geraete", default=str(WURZEL / "config" / "geraete.beispiel.json"))
    sub = ap.add_subparsers(dest="befehl", required=True)
    p = sub.add_parser("pruefe", help="AAL-Datei prüfen")
    p.add_argument("datei")
    p.add_argument("--json", action="store_true")
    d = sub.add_parser("demo", help="Simulation Fenster/Thermostat")
    d.add_argument("--regeln", default=str(WURZEL / "regeln" / "beispiel.aal"))
    d.add_argument("--zeitraffer", type=float, default=0.05, help="1.0 = Echtzeit")
    d.add_argument("--stur", action="store_true")
    d.add_argument("--kaputt", action="store_true")
    d.add_argument("--offline", action="store_true")
    s = sub.add_parser("server", help="Engine + Dashboard starten")
    s.add_argument("--host", default="127.0.0.1",
                   help="0.0.0.0 = im Heimnetz erreichbar (z. B. für das Fire-Tablet, dann mit PIN)")
    s.add_argument("--port", type=int, default=8080)
    s.add_argument("--regeln", default=str(WURZEL / "regeln" / "beispiel.aal"))
    s.add_argument("--daten", default=str(WURZEL / "daten"))
    s.add_argument("--zeitraffer", type=float, default=1.0)
    s.add_argument("--tuya", action="store_true", help="echte Tuya-Geräte lesen (Schreiben gesperrt)")
    s.add_argument("--abfrage", type=float, default=30.0, help="Tuya-Abfrageintervall in Sekunden (min. 15)")
    i = sub.add_parser("tuya-inventar", help="Tuya-Geräte und Datenpunkte auflisten (nur lesen)")
    i.add_argument("--daten", default=str(WURZEL / "daten"))
    args = ap.parse_args(argv)
    if args.befehl == "pruefe":
        return pruefe(args)
    try:
        if args.befehl == "server":
            asyncio.run(_server(args))
        elif args.befehl == "tuya-inventar":
            asyncio.run(_tuya_inventar(args))
        else:
            asyncio.run(_demo(args))
    except KeyboardInterrupt:
        print("\nBeendet.")
    except (FileNotFoundError, ValueError, OSError) as f:
        print(f"FEHLER: {f}")
        return 1
    except Exception as f:
        from .adapter.basis import VerbindungsFehler
        if isinstance(f, VerbindungsFehler):
            print(f"FEHLER: {f}")
            return 1
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
