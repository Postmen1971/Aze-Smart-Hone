"""Tuya-Adapter mit nachgebildeten Cloud-Antworten (keine echte Verbindung)."""
import hashlib
import hmac
import json

import pytest

from aze.adapter.tuya import (TuyaClient, TuyaCloudAdapter, TuyaFehler, TuyaZugang,
                              inventar, inventar_text)
from aze.geraete import GeraeteRegister
from hilfen import ausfuehren

ZUGANG = TuyaZugang("testid123", "testgeheim456", "eu")

REG = GeraeteRegister.aus_dict({"geraete": [
    {"id": "fenster", "name": "Fensterkontakt Wohnzimmer", "typ": "fensterkontakt", "standard": "Zustand",
     "tuya_id": "bf_fenster",
     "eigenschaften": [{"name": "Zustand", "typ": "zustand", "werte": ["OFFEN", "GESCHLOSSEN"],
                        "datenpunkt": "doorcontact_state", "abbildung": {"true": "OFFEN", "false": "GESCHLOSSEN"}}]},
    {"id": "thermo", "name": "Thermostat Wohnzimmer", "typ": "thermostat", "standard": "Solltemperatur",
     "tuya_id": "bf_thermo",
     "eigenschaften": [{"name": "Solltemperatur", "typ": "zahl", "einheit": "°C", "schreibbar": True,
                        "datenpunkt": "temp_set", "skala": 1},
                       {"name": "Temperatur", "typ": "zahl", "einheit": "°C", "datenpunkt": "temp_current", "skala": 1}]},
]})


class FalscheCloud:
    """Bildet die Tuya-OpenAPI nach und prüft dabei jede Signatur."""

    def __init__(self):
        self.anfragen = []
        self.geraete = {
            "bf_fenster": {"id": "bf_fenster", "name": "Fenster WZ", "online": True, "category": "mcs",
                           "local_key": "GEHEIM-LOCAL-KEY", "ip": "1.2.3.4",
                           "status": [{"code": "doorcontact_state", "value": True}]},
            "bf_thermo": {"id": "bf_thermo", "name": "Thermo WZ", "online": True, "category": "wk",
                          "local_key": "GEHEIM2", "status": [{"code": "temp_set", "value": 70},
                                                             {"code": "temp_current", "value": 215}]},
        }
        self.fehler = None

    def __call__(self, methode, url, kopf, koerper):
        self.anfragen.append((methode, url, dict(kopf)))
        pfad_query = url.split("tuyaeu.com", 1)[1]
        pfad, _, query = pfad_query.partition("?")
        params = dict(p.split("=") for p in query.split("&")) if query else None
        text = TuyaClient.zu_signierender_text(methode, pfad, params, koerper or b"")
        nachricht = kopf["client_id"] + kopf.get("access_token", "") + kopf["t"] + kopf.get("nonce", "") + text
        erwartet = hmac.new(b"testgeheim456", nachricht.encode(), hashlib.sha256).hexdigest().upper()
        if kopf["sign"] != erwartet:
            return 200, {"success": False, "code": 1004, "msg": "sign invalid"}
        if self.fehler:
            return 200, self.fehler
        if pfad == "/v1.0/token":
            assert "access_token" not in kopf
            return 200, {"success": True, "result": {"access_token": "TOKEN1", "expire_time": 7200}}
        assert kopf.get("access_token") == "TOKEN1"
        if pfad.startswith("/v1.0/devices/") and pfad.endswith("/specifications"):
            return 200, {"success": True, "result": {"functions": [{"code": "temp_set", "type": "Integer",
                                                                     "values": '{"min":50,"max":300,"scale":1}'}]}}
        if pfad.startswith("/v1.0/devices/"):
            return 200, {"success": True, "result": self.geraete[pfad.rsplit("/", 1)[1]]}
        if pfad == "/v1.0/iot-01/associated-users/devices":
            return 200, {"success": True, "result": {"devices": list(self.geraete.values()), "has_more": False}}
        return 404, {"success": False, "code": 404, "msg": "not found"}


def neuer_client(cloud):
    return TuyaClient(ZUGANG, transport=cloud, min_abstand=0)


def test_zustand_lesen_mit_skala_und_abbildung():
    async def t():
        cloud = FalscheCloud()
        adapter = TuyaCloudAdapter(neuer_client(cloud), REG)
        f = await adapter.zustand_lesen("fenster")
        assert f.online is True and f.werte == {"zustand": "OFFEN"}
        th = await adapter.zustand_lesen("thermo")
        assert th.werte == {"solltemperatur": 7.0, "temperatur": 21.5}   # Soll und Ist getrennt
        # Token wird nur einmal geholt
        assert sum(1 for a in cloud.anfragen if "/v1.0/token" in a[1]) == 1
    ausfuehren(t())


def test_schreiben_ist_gesperrt():
    async def t():
        cloud = FalscheCloud()
        adapter = TuyaCloudAdapter(neuer_client(cloud), REG)
        antwort = await adapter.befehl_senden("thermo", "solltemperatur", 7.0)
        assert not antwort.angenommen and "gesperrt" in antwort.meldung
        assert all(a[0] == "GET" for a in cloud.anfragen)      # nichts wurde gesendet
        assert adapter.ist_simulation is False
    ausfuehren(t())


def test_falsches_geheimnis_gibt_verstaendlichen_fehler():
    async def t():
        cloud = FalscheCloud()
        client = TuyaClient(TuyaZugang("testid123", "FALSCH", "eu"), transport=cloud, min_abstand=0)
        with pytest.raises(TuyaFehler) as f:
            await client.geraet("bf_thermo")
        assert "Access Secret" in str(f.value)
    ausfuehren(t())


def test_abgelaufene_testphase_wird_erklaert():
    async def t():
        cloud = FalscheCloud()
        client = neuer_client(cloud)
        await client.geraet("bf_thermo")
        cloud.fehler = {"success": False, "code": 28841002,
                        "msg": "No permissions. Your subscription to cloud development plan has expired."}
        with pytest.raises(TuyaFehler) as f:
            await client.geraet("bf_thermo")
        assert "kostenlos verlängern" in str(f.value)
    ausfuehren(t())


def test_inventar_enthaelt_keine_geheimnisse():
    async def t():
        inv = await inventar(neuer_client(FalscheCloud()))
        text = json.dumps(inv) + inventar_text(inv)
        assert "GEHEIM" not in text and "1.2.3.4" not in text
        assert {g["typ_vorschlag"] for g in inv["geraete"]} == {"fensterkontakt", "thermostat"}
        assert "temp_set" in text
    ausfuehren(t())


def test_zugang_wird_nie_ausgegeben(monkeypatch, tmp_path):
    monkeypatch.setenv("AZE_TUYA_ACCESS_ID", "abcdefgh")
    monkeypatch.setenv("AZE_TUYA_ACCESS_SECRET", "supergeheim")
    z = TuyaZugang.laden()
    assert "supergeheim" not in repr(z) and "abcdefgh" not in repr(z)
    monkeypatch.delenv("AZE_TUYA_ACCESS_ID")
    with pytest.raises(FileNotFoundError):
        TuyaZugang.laden(tmp_path / "zugang.json")


def test_engine_mit_tuya_nur_lesend():
    """Engine + Tuya-Adapter: Regel läuft im Trockenlauf, nichts wird geschaltet."""
    async def t():
        from aze.engine import Engine
        from aze.uhr import Uhr
        cloud = FalscheCloud()
        cloud.geraete["bf_fenster"]["status"][0]["value"] = False
        engine = Engine(REG, TuyaCloudAdapter(neuer_client(cloud), REG), uhr=Uhr(0.005))
        engine.regeln_laden('REGEL "R"\nWENN Fensterkontakt Wohnzimmer = OFFEN\n'
                            'DANN SETZE Thermostat Wohnzimmer Solltemperatur = 7 °C\nENDE')
        await engine.starten()
        assert engine.modus == "LIVE"
        assert engine.zustaende["thermo"].werte["temperatur"] == 21.5
        await engine.manuell_starten("R")
        await engine.regeln["R"].aufgabe
        assert engine.log.filtern(typ="TROCKENLAUF")
        assert all(a[0] == "GET" for a in cloud.anfragen)
        await engine.beenden()
    ausfuehren(t())
