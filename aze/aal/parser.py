"""Parser für die AZE Automationssprache (AAL).

Text -> Regelmodell (siehe modell.py). Fehler werden auf Deutsch mit
Zeilennummer gemeldet. Die verbindliche Grammatik steht in docs/AAL-Syntax.md.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from ..geraete import GeraeteRegister, RegisterFehler, norm
from .modell import (
    ERREICHT, FEHLER, INFO, MAX_LAUFZEIT_SEKUNDEN, MAX_SOLANGE_DURCHLAEUFE,
    MAX_WIEDERHOLUNGEN, STANDARD_LAUFZEIT_SEKUNDEN, UNKLAR, WARNUNG,
    Ergebnis, Erreichbar, Melde, Merke, Nicht, Oder, Protokolliere, Pruefe,
    Regel, Setze, Solange, Stoppe, Und, Vergleich, Warte, Wenn, Wiederhole,
    enthaelt_pruefe, schlimmste_dauer,
)


class AALFehler(Exception):
    def __init__(self, meldung: str, zeile: Optional[int] = None):
        self.meldung = meldung
        self.zeile = zeile
        super().__init__(f"Zeile {zeile}: {meldung}" if zeile else meldung)


_TOKEN = re.compile(r"""
     (?P<ws>\s+)
    |(?P<text>"[^"]*"|„[^“”"]*[“”"])
    |(?P<zeit>\d{1,2}:\d{2}(?!\d))
    |(?P<zahl>\d+(?:[.,]\d+)?)
    |(?P<op><=|>=|!=|==|≠|≤|≥|=|<|>)
    |(?P<sym>[():\-])
    |(?P<wort>[^\s"„“”=<>!≠≤≥():]+)
""", re.X)

_OP_NORM = {"==": "=", "≠": "!=", "≤": "<=", "≥": ">="}

_SEKUNDEN = {"SEKUNDE": 1, "SEKUNDEN": 1, "SEK": 1, "S": 1,
             "MINUTE": 60, "MINUTEN": 60, "MIN": 60,
             "STUNDE": 3600, "STUNDEN": 3600, "STD": 3600, "H": 3600}

GEMERKT = "GEMERKT"   # Platzhalter: der mit MERKE gespeicherte Wert

_IRGENDEIN = {"irgendein gerät", "irgendein geraet", "ein gerät", "ein geraet", "jedes gerät"}

# Wörter, die nie Teil eines Gerätenamens sein können
_STOPP_WOERTER = {"UND", "ODER", "NICHT", "DANN", "ERREICHBAR", "HOECHSTENS", "FUER"}


def kn(wort: str) -> str:
    """Schlüsselwort normalisieren: groß, Umlaute ausgeschrieben."""
    return (wort.upper().replace("Ä", "AE").replace("Ö", "OE")
            .replace("Ü", "UE").replace("ß", "SS"))


@dataclass
class Token:
    art: str
    wert: object
    roh: str

    def ist(self, *woerter) -> bool:
        return self.art == "wort" and kn(self.roh) in woerter


@dataclass
class Zeile:
    nr: int
    einr: int
    tokens: list
    text: str


def _zerlegen(text: str, nr: int) -> list:
    tokens, pos = [], 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise AALFehler(f"Unerwartetes Zeichen „{text[pos]}“", nr)
        art, roh = m.lastgroup, m.group()
        pos = m.end()
        if art == "ws":
            continue
        wert: object = roh
        if art == "text":
            wert = roh[1:-1]
        elif art == "zahl":
            wert = float(roh.replace(",", "."))
        elif art == "op":
            wert = _OP_NORM.get(roh, roh)
        tokens.append(Token(art, wert, roh))
    return tokens


def _zeilen(text: str) -> list:
    ergebnis = []
    for nr, roh in enumerate(text.splitlines(), start=1):
        roh = roh.replace("\t", "    ")
        inhalt = roh.strip()
        if not inhalt or inhalt.startswith("#") or inhalt.startswith("//"):
            continue
        einr = len(roh) - len(roh.lstrip(" "))
        ergebnis.append(Zeile(nr, einr, _zerlegen(inhalt, nr), inhalt))
    return ergebnis


class _Bedingungsleser:
    """Liest eine Bedingung aus einer Tokenliste (UND/ODER/NICHT/Klammern)."""

    def __init__(self, parser: "Parser", tokens: list, nr: int):
        self.p, self.t, self.i, self.nr = parser, tokens, 0, nr

    def _sieh(self, n=0) -> Optional[Token]:
        return self.t[self.i + n] if self.i + n < len(self.t) else None

    def lesen(self):
        if not self.t:
            raise AALFehler("Bedingung fehlt", self.nr)
        b = self._oder()
        if self.i < len(self.t):
            raise AALFehler(f"Unerwartetes „{self.t[self.i].roh}“ in der Bedingung", self.nr)
        return b

    def _oder(self):
        teile = [self._und()]
        while self._sieh() and self._sieh().ist("ODER"):
            self.i += 1
            teile.append(self._und())
        return teile[0] if len(teile) == 1 else Oder(teile)

    def _und(self):
        teile = [self._nicht()]
        while self._sieh() and self._sieh().ist("UND"):
            self.i += 1
            teile.append(self._nicht())
        return teile[0] if len(teile) == 1 else Und(teile)

    def _nicht(self):
        t = self._sieh()
        if t and t.ist("NICHT"):
            self.i += 1
            return Nicht(self._nicht())
        return self._atom()

    def _atom(self):
        t = self._sieh()
        if t is None:
            raise AALFehler("Bedingung ist unvollständig", self.nr)
        if t.art == "sym" and t.roh == "(":
            self.i += 1
            b = self._oder()
            if not (self._sieh() and self._sieh().roh == ")"):
                raise AALFehler("Schließende Klammer „)“ fehlt", self.nr)
            self.i += 1
            return b
        if t.ist("ERREICHT"):
            self.i += 1
            return Ergebnis(ERREICHT, self.nr)
        if t.ist("UNKLAR"):
            self.i += 1
            return Ergebnis(UNKLAR, self.nr)

        # Gerätebezug sammeln
        woerter = []
        while (self._sieh() and self._sieh().art in ("wort", "zahl")
               and not (self._sieh().art == "wort" and kn(self._sieh().roh) in _STOPP_WOERTER)):
            woerter.append(self._sieh().roh)
            self.i += 1
        if woerter and kn(woerter[-1]) == "IST":
            woerter.pop()
        if not woerter:
            raise AALFehler(f"Gerät erwartet, gefunden „{t.roh}“", self.nr)
        ref = " ".join(woerter)

        t = self._sieh()
        # Erreichbarkeit: "X NICHT ERREICHBAR", "X ERREICHBAR", "X = NICHT ERREICHBAR"
        start = self.i
        if t and t.art == "op" and t.wert == "=":
            self.i += 1
            t = self._sieh()
        if t and t.ist("NICHT") and self._sieh(1) and self._sieh(1).ist("ERREICHBAR"):
            self.i += 2
            return self.p._erreichbar(ref, False, self.nr)
        if t and t.ist("ERREICHBAR"):
            self.i += 1
            return self.p._erreichbar(ref, True, self.nr)
        self.i = start

        t = self._sieh()
        if not (t and t.art == "op"):
            raise AALFehler(f"Nach „{ref}“ wird ein Vergleich erwartet (=, ≠, <, >, <=, >=)", self.nr)
        op = t.wert
        self.i += 1
        wert, einheit = self._wert()
        return self.p._vergleich(ref, op, wert, einheit, self.nr)

    def _wert(self):
        t = self._sieh()
        if t is None:
            raise AALFehler("Wert fehlt", self.nr)
        vorzeichen = 1
        if t.art == "sym" and t.roh == "-":
            vorzeichen = -1
            self.i += 1
            t = self._sieh()
            if t is None or t.art != "zahl":
                raise AALFehler("Nach „-“ wird eine Zahl erwartet", self.nr)
        if t.art == "zahl":
            self.i += 1
            einheit = None
            n = self._sieh()
            if n and n.art == "wort" and kn(n.roh) not in _STOPP_WOERTER:
                einheit = n.roh
                self.i += 1
            return vorzeichen * t.wert, einheit
        if t.art in ("wort", "text"):
            self.i += 1
            return str(t.wert), None
        raise AALFehler(f"Ungültiger Wert „{t.roh}“", self.nr)


class Parser:
    def __init__(self, text: str, register: Optional[GeraeteRegister] = None):
        self.text = text
        self.quellzeilen = text.splitlines()
        self.reg = register
        self.zeilen = _zeilen(text)

    # ------------------------------------------------------------ Auflösung
    def _aufloesen(self, ref: str, nr: int):
        if self.reg is None:
            return None, None
        try:
            g, e = self.reg.aufloesen(ref)
        except RegisterFehler as f:
            # Kurzform: „UND Leistungsaufnahme < 2 Watt“ bezieht sich auf das zuletzt genannte Gerät
            letztes = getattr(self, "_letztes_geraet", None)
            if letztes is None or not str(f).startswith("Unbekanntes Gerät"):
                raise AALFehler(str(f), nr) from None
            try:
                g, e = self.reg.aufloesen(f"{letztes.name} {ref}")
            except RegisterFehler:
                raise AALFehler(str(f), nr) from None
        self._letztes_geraet = g
        return g, e

    def _vergleich(self, ref, op, wert, einheit, nr):
        g, e = self._aufloesen(ref, nr)
        if isinstance(wert, str) and kn(wert) == "GEMERKT":
            if op not in ("=", "!="):
                raise AALFehler("Mit GEMERKT sind nur = und ≠ erlaubt", nr)
            return Vergleich(ref, op, GEMERKT, None, g.id if g else None,
                             e.schluessel if e else None, nr)
        if g is not None:
            try:
                wert = self.reg.wert_pruefen(e, wert, einheit, operator=op)
            except RegisterFehler as f:
                raise AALFehler(str(f), nr) from None
            einheit = e.einheit if e.typ == "zahl" else None
        return Vergleich(ref, op, wert, einheit, g.id if g else None,
                         e.schluessel if e else None, nr)

    def _erreichbar(self, ref, erwartet, nr):
        if norm(ref) in _IRGENDEIN:
            return Erreichbar(None, erwartet, None, nr)
        g = None
        if self.reg is not None:
            try:
                g, _ = self.reg.aufloesen(ref)
            except RegisterFehler as f:
                if "Eigenschaft" not in str(f):
                    raise AALFehler(str(f), nr) from None
                # Gerät ohne Standard-Eigenschaft: nur das Gerät auflösen
                woerter = norm(ref).split()
                for kandidat in self.reg.geraete.values():
                    if norm(kandidat.name).split() == woerter:
                        g = kandidat
                if g is None:
                    raise AALFehler(str(f), nr) from None
        return Erreichbar(ref, erwartet, g.id if g else None, nr)

    def _bedingung(self, tokens, nr):
        return _Bedingungsleser(self, tokens, nr).lesen()

    # ------------------------------------------------------------ Hilfen
    @staticmethod
    def _dauer(tokens, nr, befehl) -> float:
        if not tokens or tokens[0].art != "zahl":
            raise AALFehler(f"{befehl} braucht eine Zahl, z. B. „{befehl} 10 Sekunden“", nr)
        if len(tokens) < 2 or kn(tokens[1].roh) not in _SEKUNDEN:
            raise AALFehler(f"{befehl}: Einheit fehlt (Sekunden, Minuten oder Stunden)", nr)
        if len(tokens) > 2:
            raise AALFehler(f"{befehl}: Unerwartetes „{tokens[2].roh}“", nr)
        sek = tokens[0].wert * _SEKUNDEN[kn(tokens[1].roh)]
        if sek <= 0:
            raise AALFehler(f"{befehl}: Die Dauer muss größer als 0 sein", nr)
        return sek

    @staticmethod
    def _text(tokens) -> str:
        if len(tokens) == 1 and tokens[0].art == "text":
            return tokens[0].wert
        return " ".join(t.roh if t.art != "text" else t.wert for t in tokens)

    @staticmethod
    def _finde(tokens, *woerter) -> int:
        for i, t in enumerate(tokens):
            if t.ist(*woerter):
                return i
        return -1

    # ------------------------------------------------------------ Hauptteil
    def parse(self) -> list:
        regeln, i = [], 0
        while i < len(self.zeilen):
            z = self.zeilen[i]
            if not z.tokens[0].ist("REGEL"):
                raise AALFehler(f"Eine Regel muss mit REGEL \"Name\" beginnen, gefunden: „{z.text}“", z.nr)
            regel, i = self._regel(i)
            if any(r.name == regel.name for r in regeln):
                raise AALFehler(f"Regelname „{regel.name}“ ist doppelt", regel.zeile)
            regeln.append(regel)
        return regeln

    def _regel(self, i):
        kopf = self.zeilen[i]
        if len(kopf.tokens) != 2 or kopf.tokens[1].art != "text":
            raise AALFehler('Regelname fehlt. Beispiel: REGEL "Fenster offen – Heizung absenken"', kopf.nr)
        name = kopf.tokens[1].wert.strip()
        if not name:
            raise AALFehler("Regelname darf nicht leer sein", kopf.nr)
        regel = Regel(name=name, ausloeser=None, zeile=kopf.nr)
        self._letztes_geraet = None
        i += 1

        aktionszeilen = None
        while i < len(self.zeilen):
            z = self.zeilen[i]
            t = z.tokens
            if t[0].ist("ENDE"):
                break
            if aktionszeilen is not None:
                aktionszeilen.append(z)
                i += 1
                continue
            if t[0].ist("WENN"):
                if regel.ausloeser is not None:
                    raise AALFehler("Eine Regel hat genau einen WENN-Auslöser. "
                                    "Weitere Bedingungen mit UND/ODER anhängen.", z.nr)
                bed = list(t[1:])
                i += 1
                while i < len(self.zeilen) and self.zeilen[i].tokens[0].ist("UND", "ODER"):
                    bed += self.zeilen[i].tokens
                    i += 1
                rest = []
                for kw in ("DANN", "FUER"):
                    k = self._finde(bed, kw)
                    if k >= 0:
                        rest = bed[k:] + rest
                        bed = bed[:k]
                regel.ausloeser = self._bedingung(bed, z.nr)
                if rest:
                    # FÜR / DANN in derselben Zeile: als eigene Zeilen weiterverarbeiten
                    teile, akt = [], []
                    for tok in rest:
                        if tok.ist("DANN", "FUER") and akt:
                            teile.append(akt)
                            akt = []
                        akt.append(tok)
                    teile.append(akt)
                    neu = [Zeile(z.nr, z.einr, teil, z.text) for teil in teile]
                    self.zeilen[i:i] = neu
                continue
            if t[0].ist("FUER", "SOLANGE") and aktionszeilen is None and len(t) <= 3 and \
                    len(t) > 1 and t[1].art == "zahl":
                regel.fuer_sekunden = self._dauer(t[1:], z.nr, "FÜR")
            elif t[0].ist("NUR") and len(t) > 1 and t[1].ist("WENN"):
                regel.nur_wenn = self._bedingung(t[2:], z.nr)
            elif t[0].ist("ZEITFENSTER"):
                zeiten = [x.roh for x in t[1:] if x.art == "zeit"]
                if len(zeiten) != 2:
                    raise AALFehler("ZEITFENSTER erwartet zwei Uhrzeiten, z. B. „ZEITFENSTER 06:00 BIS 22:00“", z.nr)
                for zt in zeiten:
                    h, m = map(int, zt.split(":"))
                    if h > 23 or m > 59:
                        raise AALFehler(f"Ungültige Uhrzeit {zt}", z.nr)
                regel.zeitfenster = [f"{int(x.split(':')[0]):02d}:{x.split(':')[1]}" for x in zeiten]
            elif t[0].ist("MAXLAUFZEIT"):
                sek = self._dauer(t[1:], z.nr, "MAXLAUFZEIT")
                if sek > MAX_LAUFZEIT_SEKUNDEN:
                    raise AALFehler(f"MAXLAUFZEIT darf höchstens {MAX_LAUFZEIT_SEKUNDEN // 60} Minuten sein", z.nr)
                regel.max_laufzeit = sek
            elif t[0].ist("SICHERHEITSRELEVANT"):
                regel.sicherheitsrelevant = True
            elif t[0].ist("DANN"):
                if regel.ausloeser is None:
                    raise AALFehler("DANN ohne vorheriges WENN", z.nr)
                aktionszeilen = []
                if len(t) > 1:
                    aktionszeilen.append(Zeile(z.nr, z.einr, t[1:], z.text))
            elif t[0].ist("UND", "ODER"):
                raise AALFehler(f"{t[0].roh.upper()} gehört direkt unter eine WENN-Zeile", z.nr)
            else:
                raise AALFehler(f"Unerwartet vor DANN: „{z.text}“", z.nr)
            i += 1

        if i >= len(self.zeilen):
            raise AALFehler(f"ENDE fehlt für Regel „{name}“", kopf.nr)
        ende = self.zeilen[i]
        if regel.ausloeser is None:
            raise AALFehler("WENN-Auslöser fehlt", kopf.nr)
        if not aktionszeilen:
            raise AALFehler("Die Regel hat keine Aktion (DANN …)", ende.nr)

        basis = min(z.einr for z in aktionszeilen)
        regel.aktionen, k = self._block(aktionszeilen, 0, basis)
        if k < len(aktionszeilen):
            raise AALFehler("Einrückung passt nicht", aktionszeilen[k].nr)

        regel.quelltext = "\n".join(self.quellzeilen[kopf.nr - 1:ende.nr])
        self._hinweise(regel)
        return regel, i + 1

    def _hinweise(self, regel: Regel):
        dauer = schlimmste_dauer(regel.aktionen)
        if dauer > regel.max_laufzeit:
            regel.hinweise.append(
                f"Die Wartezeiten können zusammen {dauer:g} s dauern, die MAXLAUFZEIT ist "
                f"{regel.max_laufzeit:g} s. Die Regel würde dann abgebrochen.")
        if any(isinstance(a, Wiederhole) and not enthaelt_pruefe(a.aktionen)
               for a in _alle_aktionen(regel.aktionen)):
            regel.hinweise.append("Eine WIEDERHOLE enthält kein PRÜFE – sie läuft dann immer "
                                  "alle Durchgänge und kann nicht früher erfolgreich enden.")

    # ------------------------------------------------------------ Aktionen
    def _block(self, zeilen, k, einr):
        aktionen = []
        while k < len(zeilen) and zeilen[k].einr >= einr:
            z = zeilen[k]
            if z.einr > einr:
                raise AALFehler("Unerwartete Einrückung", z.nr)
            if z.tokens[0].ist("SONST"):
                raise AALFehler("SONST ohne passendes WENN darüber", z.nr)
            aktion, k = self._anweisung(zeilen, k, einr)
            aktionen.append(aktion)
        return aktionen, k

    def _koerper(self, zeilen, k, einr, befehl, nr):
        if k < len(zeilen) and zeilen[k].einr > einr:
            return self._block(zeilen, k, zeilen[k].einr)
        raise AALFehler(f"Unter {befehl} fehlen eingerückte Aktionen", nr)

    def _einzeln(self, tokens, z):
        """Eine Aktion aus einer Tokenliste (für Kurzformen „… DANN MELDE …“)."""
        a, _ = self._anweisung([Zeile(z.nr, z.einr, tokens, z.text)], 0, z.einr)
        return a

    def _anweisung(self, zeilen, k, einr):
        z = zeilen[k]
        t = z.tokens
        if t[0].ist("UND") and len(t) > 1:          # „UND PROTOKOLLIERE …“ = weitere Aktion
            t = t[1:]
            z = Zeile(z.nr, z.einr, t, z.text)
        nr = z.nr
        kopf = kn(t[0].roh) if t[0].art == "wort" else ""

        if kopf == "WENN":
            bed = t[1:]
            d = self._finde(bed, "DANN")
            if d >= 0:
                bedingung = self._bedingung(bed[:d], nr)
                if d + 1 >= len(bed):
                    raise AALFehler("Nach DANN fehlt eine Aktion", nr)
                dann = [self._einzeln(bed[d + 1:], z)]
                k += 1
            else:
                bedingung = self._bedingung(bed, nr)
                dann, k = self._koerper(zeilen, k + 1, einr, "WENN", nr)
            sonst = []
            if k < len(zeilen) and zeilen[k].einr == einr and zeilen[k].tokens[0].ist("SONST"):
                sz = zeilen[k]
                rest = sz.tokens[1:]
                if rest and rest[0].ist("WENN"):
                    raise AALFehler("SONST WENN wird noch nicht unterstützt – bitte ein WENN "
                                    "eingerückt unter SONST schreiben", sz.nr)
                if rest:
                    sonst = [self._einzeln(rest, sz)]
                    k += 1
                else:
                    sonst, k = self._koerper(zeilen, k + 1, einr, "SONST", sz.nr)
            return Wenn(bedingung, dann, sonst, nr), k

        if kopf == "WIEDERHOLE":
            zahlen = [x for x in t[1:] if x.art == "zahl"]
            if len(zahlen) != 1:
                raise AALFehler("WIEDERHOLE braucht eine Anzahl, z. B. „WIEDERHOLE höchstens 3 Versuche:“", nr)
            n = zahlen[0].wert
            if n != int(n) or n < 1:
                raise AALFehler("Die Anzahl bei WIEDERHOLE muss eine ganze Zahl ab 1 sein", nr)
            if n > MAX_WIEDERHOLUNGEN:
                raise AALFehler(f"Höchstens {MAX_WIEDERHOLUNGEN} Wiederholungen erlaubt (Schutz vor Endlosschleifen)", nr)
            koerper, k = self._koerper(zeilen, k + 1, einr, "WIEDERHOLE", nr)
            return Wiederhole(int(n), koerper, nr), k

        if kopf == "SOLANGE":
            h = self._finde(t, "HOECHSTENS")
            if h < 0:
                raise AALFehler("SOLANGE braucht eine Grenze, z. B. „SOLANGE Steckdose Werkstatt = EIN HÖCHSTENS 5 MAL:“", nr)
            bedingung = self._bedingung(t[1:h], nr)
            zahlen = [x for x in t[h + 1:] if x.art == "zahl"]
            if not zahlen or zahlen[0].wert != int(zahlen[0].wert) or zahlen[0].wert < 1:
                raise AALFehler("Nach HÖCHSTENS fehlt eine ganze Zahl", nr)
            n = int(zahlen[0].wert)
            if n > MAX_SOLANGE_DURCHLAEUFE:
                raise AALFehler(f"SOLANGE: höchstens {MAX_SOLANGE_DURCHLAEUFE} Durchläufe erlaubt", nr)
            koerper, k = self._koerper(zeilen, k + 1, einr, "SOLANGE", nr)
            return Solange(bedingung, n, koerper, nr), k

        if kopf in ("FUER",):
            raise AALFehler("FÜR ist nur direkt unter dem WENN-Auslöser erlaubt", nr)

        # ---- einzeilige Aktionen: danach darf nichts eingerückt folgen
        aktion = self._einzeilig(t, kopf, nr)
        k += 1
        if k < len(zeilen) and zeilen[k].einr > einr:
            raise AALFehler("Unerwartete Einrückung", zeilen[k].nr)
        return aktion, k

    def _einzeilig(self, t, kopf, nr):
        if kopf == "WARTE":
            return Warte(self._dauer(t[1:], nr, "WARTE"), nr)
        if kopf == "PRUEFE":
            return Pruefe(self._bedingung(t[1:], nr), nr)
        if kopf == "MELDE":
            rest = t[1:]
            stufe = INFO
            if rest and rest[0].ist(INFO, WARNUNG, FEHLER, "ALARM"):
                stufe = FEHLER if rest[0].ist("ALARM") else kn(rest[0].roh)
                rest = rest[1:]
            if not rest:
                raise AALFehler('MELDE braucht einen Text, z. B. MELDE "Heizung abgesenkt"', nr)
            return Melde(self._text(rest), stufe, nr)
        if kopf == "PROTOKOLLIERE":
            rest = t[1:]
            if not rest:
                raise AALFehler("PROTOKOLLIERE braucht einen Text", nr)
            stufe = INFO
            if rest[0].ist(INFO, WARNUNG, FEHLER):
                stufe = kn(rest[0].roh)
                if len(rest) > 1:
                    rest = rest[1:]
            return Protokolliere(self._text(rest), stufe, nr)
        if kopf == "STOPPE":
            if len(t) > 1:
                raise AALFehler("STOPPE steht allein in der Zeile", nr)
            return Stoppe(nr)
        if kopf == "MERKE":
            ref = " ".join(x.roh for x in t[1:])
            if not ref:
                raise AALFehler("MERKE: Gerät und Eigenschaft fehlen", nr)
            g, e = self._aufloesen(ref, nr)
            return Merke(ref, g.id if g else None, e.schluessel if e else None, nr)
        if kopf == "STELLE":
            w = self._finde(t, "WIEDER")
            if w < 0 or not (w + 1 < len(t) and t[w + 1].ist("HER")):
                raise AALFehler("Schreibweise: STELLE <Gerät> <Eigenschaft> WIEDER HER", nr)
            ref = " ".join(x.roh for x in t[1:w])
            return self._setze(ref, None, None, nr, gemerkt=True)
        if kopf == "SETZE":
            t = t[1:]
        if any(x.art == "op" for x in t):
            o = next(i for i, x in enumerate(t) if x.art == "op")
            if t[o].wert != "=":
                raise AALFehler("Zum Setzen wird „=“ verwendet", nr)
            ref = " ".join(x.roh for x in t[:o])
            if not ref:
                raise AALFehler("Gerät fehlt vor „=“", nr)
            rest = t[o + 1:]
            if len(rest) == 1 and rest[0].ist("GEMERKT"):
                return self._setze(ref, None, None, nr, gemerkt=True)
            leser = _Bedingungsleser(self, rest, nr)
            wert, einheit = leser._wert()
            if leser.i < len(rest):
                raise AALFehler(f"Unerwartetes „{rest[leser.i].roh}“", nr)
            return self._setze(ref, wert, einheit, nr)
        raise AALFehler(f"Unbekannter Befehl „{t[0].roh}“", nr)

    def _setze(self, ref, wert, einheit, nr, gemerkt=False):
        g, e = self._aufloesen(ref, nr)
        if g is not None:
            try:
                if gemerkt:
                    if not e.schreibbar:
                        raise RegisterFehler(f"„{e.name}“ kann nur gelesen, nicht gesetzt werden")
                else:
                    wert = self.reg.wert_pruefen(e, wert, einheit, schreibend=True)
                    einheit = e.einheit if e.typ == "zahl" else None
            except RegisterFehler as f:
                raise AALFehler(str(f), nr) from None
        return Setze(ref, wert, einheit, g.id if g else None,
                     e.schluessel if e else None, gemerkt, nr)


def _alle_aktionen(aktionen):
    for a in aktionen:
        yield a
        if isinstance(a, Wenn):
            yield from _alle_aktionen(a.dann)
            yield from _alle_aktionen(a.sonst)
        elif isinstance(a, (Wiederhole, Solange)):
            yield from _alle_aktionen(a.aktionen)


def parse(text: str, register: Optional[GeraeteRegister] = None) -> list:
    """AAL-Text in eine Liste von Regeln übersetzen."""
    return Parser(text, register).parse()
