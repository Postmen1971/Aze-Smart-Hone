"""Tuya-Cloud-Adapter – Schritt 6: NUR LESEND.

* Nutzt die offizielle Tuya OpenAPI (signierte HTTPS-Anfragen, nur Standardbibliothek).
* Zugangsdaten kommen ausschließlich aus Umgebungsvariablen oder aus der
  lokalen Datei config/zugang.json (steht in .gitignore, wird nie hochgeladen).
* Schreibbefehle sind in diesem Schritt GESPERRT. Sie werden erst nach dem Test
  mit einem ungefährlichen Gerät freigeschaltet (Schritt 7).
* NICHT mit echten Zugangsdaten getestet – nur mit nachgebildeten Antworten.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlencode

from ..geraete import GeraeteRegister
from .basis import BefehlsAntwort, GeraeteAdapter, GeraeteZustand, VerbindungsFehler

REGIONEN = {
    "eu": "https://openapi.tuyaeu.com",          # Central Europe (Frankfurt) – Deutschland
    "eu-west": "https://openapi-weaz.tuyaeu.com",  # Western Europe
    "us": "https://openapi.tuyaus.com",
    "us-east": "https://openapi-ueaz.tuyaus.com",
    "cn": "https://openapi.tuyacn.com",
    "in": "https://openapi.tuyain.com",
}

# Diese Felder einer Tuya-Geräteantwort werden nie gespeichert oder angezeigt
GEHEIME_FELDER = {"local_key", "ip", "lat", "lon", "uid", "owner_id", "uuid", "access_token",
                  "refresh_token", "secret"}


class TuyaFehler(VerbindungsFehler):
    def __init__(self, code, meldung: str):
        self.code = code
        super().__init__(meldung)


def fehler_uebersetzen(code, msg: str) -> str:
    m = (msg or "").lower()
    if str(code) == "1004" or "sign invalid" in m:
        return "Signatur ungültig – Access ID oder Access Secret falsch, oder falsche Region gewählt"
    if str(code) in ("1010", "1011") or "token" in m:
        return "Zugangs-Token ungültig oder abgelaufen"
    if "expire" in m:
        return ("Die kostenlose Testphase eines Tuya-Dienstes ist abgelaufen. Unter Cloud → "
                "Cloud Services → IoT Core → „View details“ kostenlos verlängern (nichts kaufen!)")
    if str(code) == "1106" or "permission" in m:
        return ("Keine Berechtigung – sind im Projekt die Dienste „Smart Home Basic Service“ und "
                "„Industry Basic Service“ aktiviert und ist die App unter Devices verknüpft?")
    if str(code) == "2017" or "not exist" in m:
        return "Gerät nicht gefunden – ist es im richtigen Rechenzentrum verknüpft?"
    if str(code) == "40000309" or "frequency" in m or "limit" in m:
        return "Tuya-Anfragelimit erreicht – bitte später erneut versuchen"
    return f"Tuya meldet Fehler {code}: {msg}"


@dataclass
class TuyaZugang:
    access_id: str
    access_secret: str
    region: str = "eu"
    uid: Optional[str] = None

    def __repr__(self):            # Geheimnis nie ausgeben
        return f"TuyaZugang(access_id={self.access_id[:4]}…, region={self.region})"

    @property
    def basis_url(self) -> str:
        if self.region not in REGIONEN:
            raise ValueError(f"Unbekannte Region „{self.region}“. Möglich: {', '.join(REGIONEN)}")
        return REGIONEN[self.region]

    @classmethod
    def laden(cls, datei: Optional[Path] = None) -> "TuyaZugang":
        """Erst Umgebungsvariablen, dann die lokale Datei config/zugang.json."""
        env = os.environ
        if env.get("AZE_TUYA_ACCESS_ID") and env.get("AZE_TUYA_ACCESS_SECRET"):
            return cls(env["AZE_TUYA_ACCESS_ID"], env["AZE_TUYA_ACCESS_SECRET"],
                       env.get("AZE_TUYA_REGION", "eu"), env.get("AZE_TUYA_UID") or None)
        datei = Path(datei) if datei else Path(__file__).resolve().parents[2] / "config" / "zugang.json"
        if not datei.exists():
            raise FileNotFoundError(
                "Keine Tuya-Zugangsdaten gefunden. Entweder die Umgebungsvariablen "
                "AZE_TUYA_ACCESS_ID / AZE_TUYA_ACCESS_SECRET setzen oder config/zugang.json "
                "nach Vorlage config/zugang.vorlage.json anlegen.")
        d = json.loads(datei.read_text(encoding="utf-8"))
        if not d.get("access_id") or not d.get("access_secret") or "HIER" in d.get("access_id", ""):
            raise ValueError("config/zugang.json ist unvollständig – access_id und access_secret eintragen")
        return cls(d["access_id"], d["access_secret"], d.get("region", "eu"), d.get("uid") or None)


def _http_standard(methode: str, url: str, kopf: dict, koerper: Optional[bytes]):
    anfrage = urllib.request.Request(url, data=koerper, headers=kopf, method=methode)
    try:
        with urllib.request.urlopen(anfrage, timeout=15) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as f:
        try:
            return f.code, json.loads(f.read().decode("utf-8"))
        except Exception:
            return f.code, {}
    except (urllib.error.URLError, TimeoutError, OSError) as f:
        raise VerbindungsFehler(f"Tuya-Cloud nicht erreichbar: {f}") from None


class TuyaClient:
    def __init__(self, zugang: TuyaZugang, transport: Optional[Callable] = None,
                 zeit: Callable[[], float] = time.time, min_abstand: float = 0.25):
        self.z = zugang
        self.transport = transport or _http_standard
        self.zeit = zeit
        self.min_abstand = min_abstand
        self._token: Optional[str] = None
        self._token_ablauf = 0.0
        self._letzte = 0.0
        self._sperre = asyncio.Lock()
        self.anfragen = 0

    # ------------------------------------------------------------ Signatur
    @staticmethod
    def zu_signierender_text(methode: str, pfad: str, params: Optional[dict], koerper: bytes) -> str:
        url = pfad
        if params:
            url += "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
        inhalt_hash = hashlib.sha256(koerper or b"").hexdigest()
        return f"{methode.upper()}\n{inhalt_hash}\n\n{url}"

    def signieren(self, t: str, text: str, token: Optional[str] = None, nonce: str = "") -> str:
        nachricht = self.z.access_id + (token or "") + t + nonce + text
        return hmac.new(self.z.access_secret.encode("utf-8"), nachricht.encode("utf-8"),
                        hashlib.sha256).hexdigest().upper()

    # ------------------------------------------------------------ Anfragen
    async def _roh(self, methode, pfad, params=None, body=None, mit_token=True):
        koerper = json.dumps(body, separators=(",", ":")).encode("utf-8") if body is not None else b""
        t = str(int(self.zeit() * 1000))
        nonce = uuid.uuid4().hex
        token = self._token if mit_token else None
        sign = self.signieren(t, self.zu_signierender_text(methode, pfad, params, koerper), token, nonce)
        kopf = {"client_id": self.z.access_id, "sign": sign, "t": t, "nonce": nonce,
                "sign_method": "HMAC-SHA256", "Content-Type": "application/json"}
        if token:
            kopf["access_token"] = token
        url = self.z.basis_url + pfad + ("?" + urlencode(sorted(params.items())) if params else "")
        async with self._sperre:                       # Anfragen nicht gleichzeitig, mit Mindestabstand
            warten = self.min_abstand - (self.zeit() - self._letzte)
            if warten > 0:
                await asyncio.sleep(warten)
            self._letzte = self.zeit()
            self.anfragen += 1
            status, antwort = await asyncio.to_thread(
                self.transport, methode.upper(), url, kopf, koerper or None)
        if not isinstance(antwort, dict):
            raise VerbindungsFehler(f"Unerwartete Antwort von Tuya (HTTP {status})")
        if not antwort.get("success", False):
            code, msg = antwort.get("code"), antwort.get("msg", "")
            raise TuyaFehler(code, fehler_uebersetzen(code, msg))
        return antwort.get("result")

    async def _token_holen(self):
        if self._token and self.zeit() < self._token_ablauf - 60:
            return
        self._token = None
        r = await self._roh("GET", "/v1.0/token", {"grant_type": 1}, mit_token=False)
        self._token = r["access_token"]
        self._token_ablauf = self.zeit() + int(r.get("expire_time", 3600))

    async def anfrage(self, methode, pfad, params=None, body=None):
        await self._token_holen()
        try:
            return await self._roh(methode, pfad, params, body)
        except TuyaFehler as f:
            if str(f.code) in ("1010", "1011"):        # Token abgelaufen: einmal neu holen
                self._token = None
                await self._token_holen()
                return await self._roh(methode, pfad, params, body)
            raise

    # ------------------------------------------------------------ Bequeme Abfragen
    async def geraete_liste(self) -> list:
        if self.z.uid:
            return await self.anfrage("GET", f"/v1.0/users/{self.z.uid}/devices") or []
        geraete, letzte_id = [], None
        for _ in range(20):                            # Blättern, aber begrenzt
            params = {"size": 100}
            if letzte_id:
                params["last_row_key"] = letzte_id
            r = await self.anfrage("GET", "/v1.0/iot-01/associated-users/devices", params) or {}
            geraete += r.get("devices", [])
            if not r.get("has_more"):
                break
            letzte_id = r.get("last_row_key")
        return geraete

    async def geraet(self, tuya_id: str) -> dict:
        return await self.anfrage("GET", f"/v1.0/devices/{tuya_id}") or {}

    async def spezifikation(self, tuya_id: str) -> dict:
        return await self.anfrage("GET", f"/v1.0/devices/{tuya_id}/specifications") or {}


def bereinigen(geraet: dict) -> dict:
    return {k: v for k, v in geraet.items() if k not in GEHEIME_FELDER}


class TuyaCloudAdapter(GeraeteAdapter):
    """Liest Gerätezustände aus der Tuya-Cloud. Schreiben ist (noch) gesperrt."""
    ist_simulation = False
    name = "Tuya Cloud (nur lesen)"
    schreiben_erlaubt = False

    def __init__(self, client: TuyaClient, register: GeraeteRegister):
        super().__init__()
        self.client = client
        self.reg = register
        fehlend = [g.name for g in register.geraete.values() if not g.tuya_id]
        if fehlend:
            raise ValueError("Diesen Geräten fehlt die tuya_id: " + ", ".join(fehlend))

    async def zustand_lesen(self, geraet_id: str) -> GeraeteZustand:
        g = self.reg.get(geraet_id)
        daten = await self.client.geraet(g.tuya_id)
        online = daten.get("online")
        roh = {s.get("code"): s.get("value") for s in daten.get("status", [])}
        werte = {}
        for schluessel, e in g.eigenschaften.items():
            if e.datenpunkt and e.datenpunkt in roh:
                werte[schluessel] = e.von_roh(roh[e.datenpunkt])
        return GeraeteZustand(online=bool(online) if online is not None else None, werte=werte)

    async def befehl_senden(self, geraet_id, eigenschaft, wert) -> BefehlsAntwort:
        return BefehlsAntwort(False, "Schreiben ist noch gesperrt (Schritt 6: Tuya nur lesend)")


# ---------------------------------------------------------------- Inventar
KATEGORIE_VORSCHLAG = {
    "wk": "thermostat", "wkf": "thermostat", "mcs": "fensterkontakt",
    "cz": "steckdose", "pc": "steckdose", "kg": "schalter", "dj": "lampe", "dd": "lampe",
    "wsdcg": "thermometer", "pir": "bewegungsmelder", "hps": "praesenzmelder",
}


async def inventar(client: TuyaClient) -> dict:
    """Alle verknüpften Geräte mit Datenpunkten – ohne Geheimnisse (kein local_key)."""
    ergebnis = {"erstellt": time.strftime("%Y-%m-%d %H:%M"), "region": client.z.region, "geraete": []}
    for g in await client.geraete_liste():
        eintrag = bereinigen(g)
        try:
            eintrag["spezifikation"] = await client.spezifikation(g["id"])
        except TuyaFehler as f:
            eintrag["spezifikation_fehler"] = str(f)
        eintrag["typ_vorschlag"] = KATEGORIE_VORSCHLAG.get(g.get("category"), "unbekannt")
        ergebnis["geraete"].append(eintrag)
    return ergebnis


def inventar_text(inv: dict) -> str:
    zeilen = [f"Tuya-Inventar ({inv['region']}, {inv['erstellt']}): {len(inv['geraete'])} Geräte", ""]
    for g in inv["geraete"]:
        status = "online" if g.get("online") else "OFFLINE"
        zeilen.append(f"■ {g.get('name')}  [{g.get('category')} → {g['typ_vorschlag']}]  {status}")
        zeilen.append(f"    Produkt: {g.get('product_name', '?')}   ID: {g.get('id')}")
        for s in g.get("status", []):
            zeilen.append(f"    • {s.get('code')} = {s.get('value')!r}")
        spez = g.get("spezifikation") or {}
        for f in spez.get("functions", []):
            zeilen.append(f"    ✎ schreibbar: {f.get('code')} ({f.get('type')}) {f.get('values')}")
        if g.get("spezifikation_fehler"):
            zeilen.append(f"    ! {g['spezifikation_fehler']}")
        zeilen.append("")
    return "\n".join(zeilen)
