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
    args = ap.parse_args(argv)
    if args.befehl == "pruefe":
        return pruefe(args)
    asyncio.run(_demo(args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
