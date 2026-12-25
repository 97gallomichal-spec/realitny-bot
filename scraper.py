# -*- coding: utf-8 -*-
"""
Realitný bot — hľadá byty na kúpu v Bratislave podľa kritérií v config.py.

Beží na GitHub Actions každú hodinu:
  1. prejde portály (nehnutelnosti.sk, topreality.sk, reality.bazos.sk),
  2. inzeráty uloží do databázy data/listings.json (pamätá si, kedy sa byt
     objavil, históriu ceny a kedy zmizol),
  3. ku každému nájde ulicu na mape (OpenStreetMap, cache v data/geocache.json),
  4. vygeneruje dáta pre mapu docs/data.json (stránka docs/index.html),
  5. nové vyhovujúce byty pošle e-mailom (ak sú nastavené SMTP tajomstvá).

Appky Tower Finance sa NIJAKO netýka.
"""

import os
import re
import sys
import json
import html
import math
import time
import smtplib
import hashlib
import datetime
import unicodedata
import urllib.parse
import urllib.request
import urllib.error
from email.mime.text import MIMEText

import config

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")
DOCS_DIR = os.path.join(ROOT, "docs")
DB_FILE = os.path.join(DATA_DIR, "listings.json")
SEEN_FILE = os.path.join(DATA_DIR, "seen.json")
GEO_FILE = os.path.join(DATA_DIR, "geocache.json")
WEB_DATA = os.path.join(DOCS_DIR, "data.json")

# Režim prenájmu (python scraper.py --rent): vlastná databáza aj dáta pre stránku,
# geokódovacia pamäť je spoločná.
RENT = "--rent" in sys.argv
if RENT:
    DB_FILE = os.path.join(DATA_DIR, "rent.json")
    SEEN_FILE = os.path.join(DATA_DIR, "rent_seen.json")
    WEB_DATA = os.path.join(DOCS_DIR, "rent.json")
# Časový rozpočet behu v minútach (--budget=N). Keď dôjde, bot prestane sťahovať,
# uloží, čo má, a zvyšok dorobí v ďalšom behu (GitHub inak beh zabije bez uloženia).
START = time.time()
BUDGET = next((float(a.split("=", 1)[1]) for a in sys.argv if a.startswith("--budget=")), 0)


def time_up(share=1.0):
    """True, keď uplynul daný podiel časového rozpočtu (0 = bez limitu)."""
    return bool(BUDGET) and time.time() - START > BUDGET * 60 * share


PRICE_MAX = getattr(config, "CENA_MAX_PRENAJOM", 1500) if RENT else config.CENA_MAX
PRICE_MIN = 0 if RENT else (config.CENA_MIN or 0)
PRICE_FLOOR = 150 if RENT else 1000   # menej = nezmysel (záloha, cena za m², omyl)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
NOMINATIM_UA = "realitny-bot/2.0 (osobne hladanie bytu; github.com/97gallomichal-spec/realitny-bot)"

UTC = datetime.timezone.utc
NOW = datetime.datetime.now(UTC)
NOW_ISO = NOW.replace(microsecond=0).isoformat()

PORTAL_LABEL = {"nehnutelnosti": "Nehnuteľnosti.sk", "topreality": "TopReality.sk",
                "bazos": "Bazoš", "reality": "Reality.sk"}

DISTRICTS = ["Staré Mesto", "Ružinov", "Vrakuňa", "Podunajské Biskupice", "Nové Mesto",
             "Rača", "Vajnory", "Karlova Ves", "Dúbravka", "Lamač", "Devín",
             "Devínska Nová Ves", "Záhorská Bystrica", "Petržalka", "Jarovce",
             "Rusovce", "Čunovo"]
# štvrte a sídliská, ktoré inzerenti píšu namiesto mestskej časti
AREA_ALIASES = {  # regulárne výrazy nad textom bez diakritiky
    r"\bnivy\b|\bnivach\b": "Ružinov", r"\btrnavk": "Ružinov", r"\bprievoz": "Ružinov",
    r"\bposen": "Ružinov", r"\bstrkovec": "Ružinov", r"\btravnik": "Ružinov",
    r"\bostredk": "Ružinov", r"\bpalenisk": "Ružinov", r"mierov\w* kolon": "Ružinov",
    r"\bruzinov": "Ružinov", r"\bkramar": "Nové Mesto", r"\bkolib": "Nové Mesto",
    r"\bkuchajd": "Nové Mesto", r"jurajov\w* dvor": "Nové Mesto", r"\bnovom meste\b": "Nové Mesto",
    r"\bstarom meste\b|\bcentrum mesta\b": "Staré Mesto", r"\bborik": "Staré Mesto",
    r"\bpalisad": "Staré Mesto", r"\bpetrzalk|\bovsist|\bslnecnic|\bkopcian|\bdvory\b|\bluky\b|\bhaje\b": "Petržalka",
    r"dlh\w* diel|mlynsk\w* dolin|karlov\w* ves|karlovej vsi|\bkarlovk": "Karlova Ves",
    r"\bkutik|\bdubravk": "Dúbravka", r"\bkrasnan|\braci\b|\braca\b|\bvychodne\b": "Rača",
    r"\bvrakun": "Vrakuňa", r"podunajsk\w* biskupic|\bbiskupic": "Podunajské Biskupice",
    r"devinsk\w* nov\w* v|\bdnv\b": "Devínska Nová Ves", r"zahorsk\w* bystric": "Záhorská Bystrica",
    r"\blamac": "Lamač", r"\bvajnor": "Vajnory", r"\bjarovc": "Jarovce", r"\brusovc": "Rusovce",
    r"\bcunov": "Čunovo", r"\bdevine?\b": "Devín",
}
# PSČ -> mestská časť (pre Bazoš, kde je často len PSČ)
ZIP_DISTRICT = {
    "811": "Staré Mesto", "821 01": "Ružinov", "821 02": "Ružinov", "821 03": "Ružinov",
    "821 04": "Ružinov", "821 05": "Ružinov", "821 06": "Podunajské Biskupice",
    "821 07": "Vrakuňa", "821 08": "Ružinov", "821 09": "Ružinov", "831 01": "Nové Mesto",
    "831 02": "Nové Mesto", "831 03": "Nové Mesto", "831 04": "Nové Mesto",
    "831 06": "Rača", "831 07": "Vajnory", "831 51": "Rača", "831 52": "Nové Mesto",
    "831 53": "Nové Mesto", "831 54": "Nové Mesto", "841 01": "Dúbravka",
    "841 02": "Dúbravka", "841 03": "Lamač", "841 04": "Karlova Ves", "841 05": "Karlova Ves",
    "841 06": "Záhorská Bystrica", "841 07": "Devínska Nová Ves", "841 08": "Devínska Nová Ves",
    "841 10": "Devín", "851 01": "Petržalka", "851 02": "Petržalka", "851 03": "Petržalka",
    "851 04": "Petržalka", "851 05": "Petržalka", "851 06": "Petržalka", "851 07": "Petržalka",
    "851 08": "Jarovce", "851 09": "Jarovce", "851 10": "Rusovce", "851 11": "Čunovo",
}


# ── Pomocné funkcie ─────────────────────────────────────────────────────────
def log(*a):
    print(*a, flush=True)


def norm(text):
    """Malé písmená bez diakritiky a interpunkcie."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return t


def key(text):
    return re.sub(r"[^a-z0-9]+", " ", norm(text)).strip()


_last_hit = {}


def fetch(url, delay=1.5, tries=3, ua=UA):
    """Stiahne stránku (zdvorilo, s pauzou medzi požiadavkami na ten istý web)."""
    host = urllib.parse.urlparse(url).netloc
    for attempt in range(tries):
        wait = _last_hit.get(host, 0) + delay - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_hit[host] = time.time()
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": ua, "Accept-Language": "sk,cs;q=0.9,en;q=0.8",
                "Accept": "text/html,application/json;q=0.9,*/*;q=0.8"})
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read().decode(r.headers.get_content_charset() or "utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                return None
            log(f"   ⚠ HTTP {e.code}: {url}")
            if e.code in (429, 503, 509, 629):
                time.sleep(20 * (attempt + 1))
        except Exception as e:
            log(f"   ⚠ chyba siete: {type(e).__name__} ({url})")
        time.sleep(3 * (attempt + 1))
    return None


def num(s):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).replace("\xa0", " ").replace(" ", " ")
    m = re.search(r"\d[\d ]*(?:[.,]\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def rooms_from(text):
    """0 = garsónka/dvojgarsónka, inak počet izieb."""
    t = norm(text)
    if re.search(r"dvojgar[sz]on", t):
        return 1.5
    if re.search(r"gar[sz]on|studio\b", t):
        return 0
    m = re.search(r"(?<![\d,.])([1-6])(?:[.,]5)?\s*-?\s*(?:izb|iz\b|i\b|i\s+byt|kk\b|\+\s*kk|\+\s*1)", t)
    if m:
        return int(m.group(1))
    for w, n in (("jednoizb", 1), ("dvojizb", 2), ("trojizb", 3), ("stvorizb", 4)):
        if w in t:
            return n
    return None


def district_from(text):
    t = key(text)
    for d in sorted(DISTRICTS, key=len, reverse=True):
        if re.search(r"\b" + key(d) + r"\b", t):
            return d
    for rx, d in AREA_ALIASES.items():
        if re.search(rx, t):
            return d
    return None


def matches_type(text):
    h = norm(text)
    return any(re.search(p, h) for p in config.TYPY_REGEX)


def classify_condition(text, state=""):
    """'povodny' | 'rekonstruovany' | 'novostavba' | 'neznamy'."""
    s = norm(state)
    if "novostav" in s or "vo vystavbe" in s:
        return "novostavba"
    if "kompletna rekon" in s or "ciastocna rekon" in s:
        return "rekonstruovany"
    if "povodny" in s:
        return "povodny"
    h = norm(text)
    for pat in config.STAV_VYLUCIT:
        if re.search(pat, h):
            return "novostavba" if re.search(r"novostav|developer|kolaud|holobyt|rezidenc|novy\s+projekt|nova\s+vystavb", pat) else "rekonstruovany"
    for pat in config.STAV_POVODNY:
        if re.search(pat, h):
            return "povodny"
    return "neznamy"


def passes_condition(cond):
    if not config.FILTROVAT_STAV:
        return True
    if getattr(config, "STAV_MODE", "rozumny") == "prisny":
        return cond == "povodny"
    return cond in ("povodny", "neznamy")


def in_city(location):
    allowed = getattr(config, "LOKALITA_POVOLENA", None)
    return not allowed or any(a in norm(location) for a in allowed)


# ── Portál: Nehnuteľnosti.sk ────────────────────────────────────────────────
# kategórie: garsónky 300000, 1-izb 11, 2-izb 12, dvojgarsónky 300003, 3-izb 300001, 4-izb 14
NN_CATEGORIES = [300000, 300003, 11, 12]


def _rsc(page):
    out = []
    for c in re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', page, re.S):
        try:
            out.append(json.loads('"' + c + '"'))
        except Exception:
            pass
    return "".join(out)


def _json_at(txt, start):
    depth, instr, esc = 0, False, False
    for j in range(start, len(txt)):
        c = txt[j]
        if instr:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                instr = False
            continue
        if c == '"':
            instr = True
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
            if depth == 0:
                return json.loads(txt[start:j + 1])
    return None


def nn_page(page, cats=None, pfrom=0, pto=None):
    cats = "&".join(f"categories={c}" for c in (cats or getattr(config, "NN_KATEGORIE", NN_CATEGORIES)))
    url = (f"https://www.nehnutelnosti.sk/vysledky/bratislava/{'prenajom' if RENT else 'predaj'}?{cats}"
           + (f"&priceFrom={pfrom}" if pfrom else "")
           + f"&priceTo={pto or PRICE_MAX}&order=NEWEST&page={page}")
    raw = fetch(url)
    if not raw:
        return [], 0
    t = _rsc(raw)
    total = int((re.search(r'"totalCount":(\d+)', t) or [0, 0])[1])
    k = t.find('"items":[{"advertisement"')
    items = _json_at(t, k + 8) if k >= 0 else []
    descs = {}
    for m in re.finditer(r'schema/Product/([^"]+)","name":"(?:[^"\\]|\\.)*","category":"(?:[^"\\]|\\.)*","description":"((?:[^"\\]|\\.)*)"', t):
        try:
            descs[m.group(1)] = json.loads('"' + m.group(2) + '"')
        except Exception:
            pass
    D = lambda v: v if isinstance(v, dict) else {}
    S = lambda v: v if isinstance(v, str) and not v.startswith("$") else ""
    out = []
    for it in items or []:
        a = D(it.get("advertisement"))
        aid = S(a.get("id"))
        if not aid or a.get("isDevProject") is True:
            continue
        loc = S(D(a.get("address")).get("location"))
        parts = [p.strip() for p in loc.split(",")]
        street = parts[0] if parts and not parts[0].startswith(("Bratislava", "okres")) else ""
        city = next((p for p in parts if p.startswith("Bratislava")), loc)
        price_s = S(D(a.get("price")).get("price"))
        area = a.get("area")
        agency = S(D(a.get("agency")).get("nameOfAdvertiser"))
        out.append({
            "id": f"nehnutelnosti:{aid}", "portal": "nehnutelnosti",
            "url": f"https://www.nehnutelnosti.sk/detail/{aid}/{S(a.get('slug'))}",
            "title": S(a.get("title")), "kind": S(a.get("subcategory")),
            "price": num(price_s) if "€" in price_s else None,
            "area": num(area) if isinstance(area, (int, float)) else num(S(area)),
            "state": S(a.get("realEstateState")), "location": city,
            "street": street, "district": district_from(city),
            "seller": agency, "private": not agency,
            "image": S(D(a.get("photos")).get("previewPhotoSmallUrl")),
            "desc": descs.get(aid, ""),
        })
    return out, math.ceil(total / 30) if total else 0


def nn_detail(url):
    """Detail inzerátu: GPS bod, poschodie, výťah, konštrukcia, rok výstavby."""
    raw = fetch(url, delay=1.5)
    if not raw:
        return None
    t = _rsc(raw)
    out = {}
    m = re.search(r'"point":\{"latitude":"?([\d.]+)"?,"longitude":"?([\d.]+)"?(?:,"radius":(\d+))?', t)
    if m:
        out["gps"] = [round(float(m.group(1)), 6), round(float(m.group(2)), 6), int(m.group(3) or 0)]
    k = t.find('"parameters":{"title"')
    if k >= 0:
        try:
            par = _json_at(t, k + len('"parameters":'))
        except Exception:
            par = None
        if isinstance(par, dict):
            for src, dst in (("floor", "floor_d"), ("numberOfFloors", "floors"), ("hasElevator", "elevator"),
                             ("construction", "construction"), ("yearOfConstruction", "year")):
                v = par.get(src)
                if v not in (None, "", "$undefined"):
                    out[dst] = v
            for a in par.get("attributes") or []:
                if isinstance(a, dict) and a.get("label") == "Vlastníctvo":
                    out["ownership"] = a.get("value")
            pc = (par.get("price") or {}).get("powerCosts") if isinstance(par.get("price"), dict) else None
            if isinstance(pc, dict):
                v = num(pc.get("value")) if isinstance(pc.get("value"), str) and not pc["value"].startswith("$") else None
                inc = pc.get("areIncluded") is True
                if v or inc:
                    out["pc"] = [v, inc]
    if RENT:
        out["etxt"] = energy_snippets(_longest_desc(t))
    return out


def _longest_desc(t):
    best = ""
    for m in re.finditer(r'"description"\s*:\s*"((?:[^"\\]|\\.){80,})"', t):
        if len(m.group(1)) > len(best):
            best = m.group(1)
    try:
        return json.loads('"' + best + '"')
    except Exception:
        return best


def text_detail(it):
    """Celý popis inzerátu z TopReality / Bazoša (kvôli energiám pri prenájme)."""
    raw = fetch(it["url"], delay=2.5 if it["portal"] == "bazos" else 1.5)
    if not raw:
        return None
    if it["portal"] == "bazos":
        m = re.search(r"class=popisdetail>(.*?)</div>", raw, re.S)
        txt = html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))) if m else ""
    else:
        txt = _longest_desc(raw)
    return {"etxt": energy_snippets(txt)}


# ── Portál: TopReality.sk ───────────────────────────────────────────────────
# typy: garsónka 101, dvojgarsónka 108, 1-izb 102, 2-izb 103, 3-izb 104
TR_TYPES = [101, 108, 102, 103]


def tr_page(page):
    types = "&".join(f"type%5B%5D={t}" for t in getattr(config, "TR_TYPY", TR_TYPES))
    base = "https://www.topreality.sk/vyhladavanie-nehnutelnosti" + (f"-{page}" if page > 1 else "") + ".html"
    url = (f"{base}?{types}&form={3 if RENT else 1}&obec=c100-Bratislavsk%C3%BD+kraj&region%5B0%5D=100"
           f"&cena_do={PRICE_MAX}&sort=id_desc&n_search=search&searchType=string")
    raw = fetch(url)
    if not raw:
        return [], 0
    last = max([int(x) for x in re.findall(r"vyhladavanie-nehnutelnosti-(\d+)\.html", raw)] or [1])
    out = []
    for blk in re.split(r'(?=<div class="col-lg-12 col-md-6 col-12 item-col)', raw)[1:]:
        g = lambda k: html.unescape((re.search(r'data-ga4-container-' + k + r'="([^"]*)"', blk) or [0, ""])[1])
        iid = g("item_id_generic")
        city = html.unescape((re.search(r'location-city">([^<]*)', blk) or [0, ""])[1]).strip()
        if not iid:
            continue
        href = (re.search(r'href="(https://www\.topreality\.sk/[^"]+r\d+\.html)"', blk) or [0, ""])[1]
        street = html.unescape((re.search(r'location-address">([^<]*)', blk) or [0, ""])[1]).strip().rstrip(",").strip()
        area = (re.search(r"<strong>([\d.,]+)</strong>\s*m<sup>2", blk) or [0, None])[1]
        desc = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", (re.search(r'<p class="[^"]*(?:description|text)[^"]*"[^>]*>(.*?)</p>', blk, re.S) or [0, ""])[1]))).strip()
        photo = (re.search(r'data-src="(/topfoto/[^"]+)"', blk) or [0, ""])[1]
        price = num(g("price"))
        out.append({
            "id": f"topreality:{iid}", "portal": "topreality", "url": href,
            "title": g("item_name"), "kind": g("item_category2"),
            "price": price if price and price > PRICE_FLOOR else None,
            "area": num(area), "state": "", "location": city,
            "street": street, "district": district_from(city),
            "seller": g("affiliation"), "private": "súkrom" in g("affiliation").lower(),
            "image": ("https://www.topreality.sk" + photo.replace("-5.jpg", "-1.jpg")) if photo else "",
            "desc": desc,
        })
    return out, last


# ── Portál: Bazoš ───────────────────────────────────────────────────────────
STREET_RX = re.compile(
    r"(?:\bna\s+|\bulic[ia]\s+|\bul\.\s*|\bulica\s+)"
    r"((?:[A-ZÁČĎÉÍĽĹŇÓÔŔŠŤÚÝŽ][a-záäčďéíľĺňóôŕšťúýž]+\.?\s){0,2}[A-ZÁČĎÉÍĽĹŇÓÔŔŠŤÚÝŽ][a-záäčďéíľĺňóôŕšťúýž]{3,})")
NOT_STREET = {"Slovensku", "Bratislave", "Bratislava", "Petržalke", "Ružinove", "Dúbravke",
              "Rači", "Kramároch", "Kolibe", "Trnávke", "Prievoze", "Vrakuni", "Lamači",
              "Devíne", "Jarovciach", "Rusovciach", "Čunove", "Vajnoroch", "Nivách",
              "Dlhých", "Mieste", "Meste", "Predaj", "Prenájom", "Kúpu", "Ponuke",
              "Ponúkame", "Ponúkam", "Prenajmem", "Prenajmeme", "Predám", "Dlhodobo", "Dlhodobý"}


_bz_step = [20]  # počet inzerátov na stranu (Bazoš ho mení, zistí sa z odkazov na 1. strane)


def bz_page(page):
    q = urllib.parse.urlencode({"hlokalita": config.LOKALITA, "humkreis": config.OKRUH_KM,
                                "cenaod": PRICE_MIN or "", "cenado": PRICE_MAX})
    off = (page - 1) * _bz_step[0]
    sect = "prenajmu" if RENT else "predam"
    url = f"https://reality.bazos.sk/{sect}/byt/" + (f"{off}/" if off else "") + "?" + q
    raw = fetch(url, delay=2.5)
    if not raw:
        return [], 0
    offs = [int(x) for x in re.findall(r'href="/' + sect + r'/byt/(\d+)/', raw)]
    if offs:
        _bz_step[0] = min(o for o in offs if o > 0) if page == 1 else _bz_step[0]
    total = (max(offs) + _bz_step[0]) if offs else 0
    m_tot = re.search(r"Vyberajte z ([\d\s\xa0]+) inzer", raw)
    if m_tot and not offs:
        total = int(num(m_tot.group(1)) or 0)
    out = []
    for blk in raw.split('<div class="inzeraty inzeratyflex">')[1:]:
        m = re.search(r'href="(?:https://reality\.bazos\.sk)?/inzerat/(\d+)/([^"]+)"', blk)
        if not m:
            continue
        title = html.unescape((re.search(r"class=nadpis><a[^>]*>([^<]*)", blk) or [0, ""])[1]).strip()
        desc = html.unescape(re.sub(r"<[^>]+>", " ", (re.search(r"class=popis>(.*?)</div>", blk, re.S) or [0, ""])[1])).strip()
        loc = html.unescape(re.sub(r"<br>", " ", (re.search(r'inzeratylok">(.*?)</div>', blk, re.S) or [0, ""])[1])).strip()
        price = num((re.search(r'inzeratycena"><b><span[^>]*>([^<]*)', blk) or [0, ""])[1])
        img = (re.search(r'<img src="([^"]+)"', blk) or [0, ""])[1]
        text = f"{title} {desc}"
        if re.search(r"\b(hľadám|hladam|kúpim|kupim|vymením|vymenim|hľadáme|hladame)\b", text, re.I):
            continue
        am = re.search(r"(\d{2,3}(?:[.,]\d+)?)\s*(?:m2|m²|㎡|m\s?2|metrov)", text)
        street = ""
        for sm in STREET_RX.finditer(f"{title}. {desc}"):
            cand = sm.group(1).strip()
            if cand.split()[-1] not in NOT_STREET and not district_from(cand):
                street = cand
                break
        zipc = (re.search(r"(\d{3} \d{2})", loc) or [0, ""])[1]
        out.append({
            "id": f"bazos:{m.group(1)}", "portal": "bazos",
            "url": f"https://reality.bazos.sk/inzerat/{m.group(1)}/{m.group(2)}",
            "title": title, "kind": "", "price": price if price and price > PRICE_FLOOR else None,
            "area": num(am.group(1)) if am else None, "state": "",
            "location": loc, "street": street,
            "district": district_from(text) or ZIP_DISTRICT.get(zipc) or ZIP_DISTRICT.get(zipc[:3]),
            "seller": "", "private": not re.search(r"\b(RK|realitn\w+|makl[eé]r\w*|proviz\w*)\b", text, re.I),
            "image": img, "desc": desc,
        })
    return out, math.ceil(total / _bz_step[0]) if total else 0


# inzeráty, ktoré nie sú predaj bytu (prenájom, dopyt realitky)
NOT_SALE = re.compile(r"\bprenaj|\bna prenajom|chystate sa predavat|mam zaujem|\bkupim\b|\bhladam\b|vymenim"
                      r"|komercn\w* priestor|obchodn\w* priestor|kancelarsk\w* priestor|hausbot|houseboat")

# pri prenájme: izby/spolubývanie, krátkodobé ubytovanie, predaj, dopyt
NOT_RENT = re.compile(r"\bkupim\b|\bhladam\b|\bhladame\b|vymenim|\bpredam\b|\bna predaj\b|\bpredaj\b"
                      r"|prenaj\w* (?:\w+ )?izb[yu]\b|\bizb[au] (?:na prenajom|v \d|v byte|pre )|\bizbu\b"
                      r"|spolubyv|ubytovan|kratkodob|\bna dni\b|airbnb|\bpodnajom izby"
                      r"|komercn\w* priestor|obchodn\w* priestor|kancelarsk\w* priestor|garazov\w* stati\w* na prenajom$")


def nn_slices():
    """Nehnutelnosti.sk ukáže najviac ~1000 inzerátov na hľadanie (33 strán),
    preto sa plný zber delí podľa typu bytu a cenových pásiem."""
    bands, lo = [], 0
    for hi in (150000, 200000, 250000, 300000, 350000, 400000, 500000, 750000, 1000000):
        if lo >= config.CENA_MAX or RENT:
            break
        bands.append((lo, min(hi, config.CENA_MAX)))
    if RENT:
        bands = [(0, PRICE_MAX)]
        lo = hi
    return [([c], a, b) for c in getattr(config, "NN_KATEGORIE", NN_CATEGORIES) for a, b in bands]


PORTALS = {"nehnutelnosti": nn_page, "topreality": tr_page, "bazos": bz_page}


def crawl(name, fn, known, full):
    """Prejde portál; nehnutelnosti.sk pri plnom zbere po častiach (limit 1000)."""
    if name == "nehnutelnosti" and full and not RENT:  # prenájmov je pod limitom 1000
        got, ok_all = [], True
        for cats, a, b in nn_slices():
            part, ok = crawl_pages(f"{name} {cats[0]} {a // 1000}-{b // 1000}k",
                                   lambda p: nn_page(p, cats, a, b), known, True)
            got += part
            ok_all = ok_all and (ok or not part)
        return got, ok_all
    return crawl_pages(name, fn, known, full)


def crawl_pages(name, fn, known, full):
    """Prejde stránky portálu. Plný beh ide do konca; rýchly končí, keď nič nové."""
    got, page, pages, quiet = [], 1, 1, 0
    limit = getattr(config, "MAX_STRAN_PLNY", 120) if full else getattr(config, "MAX_STRAN", 3)
    while page <= min(max(pages, 1), limit):
        if time_up(0.55):
            log(f"   ⏱ {name}: dochádza čas, zvyšok strán nabudúce")
            return got, False
        items, pages_found = fn(page)
        pages = max(pages, pages_found)
        log(f"   {name} strana {page}/{pages or '?'}: {len(items)}")
        if not items:
            break
        got += items
        if not full:
            quiet = quiet + 1 if all(i["id"] in known for i in items) else 0
            if quiet >= 2:
                break
        page += 1
    complete = full and (page > pages or page > limit) and bool(got)
    return got, complete


# ── Geokódovanie (OpenStreetMap Nominatim) ──────────────────────────────────
ABBR = [(r"\bčsl\.\s*|\bčs\.\s*", "Československých "), (r"\bnám\.\s*", "námestie "),
        (r"\bgen\.\s*", "Generála "), (r"\bplk\.\s*", "Plukovníka "), (r"\bkpt\.\s*", "Kapitána "),
        (r"\bsv\.\s*", "Svätého "), (r"\bnábr\.\s*", "nábrežie "), (r"\bdr\.\s*", "Doktora "),
        (r"\bprof\.\s*", "Profesora "), (r"\bm\.\s*r\.\s*", "Milana Rastislava "),
        (r"\bj\.\s*", ""), (r"\bul\.\s*", "")]


def street_variants(st):
    for rx, rep in ABBR:
        st = re.sub(rx, rep, st, flags=re.I)
    st = re.sub(r"\s+(ulici|ulica|ul\.?|ulicu)$", "", st.strip(), flags=re.I)
    st = re.sub(r"\s+\d+[A-Za-z]?(/\w+)?$", "", st).strip()
    out = [st]
    w = st.split()
    if w:
        last = w[-1]
        for suf, rep in (("ovej", "ova"), ("skej", "ská"), ("ckej", "cká"), ("ej", "á"), ("ej", "a"), ("ici", "ica")):
            if last.endswith(suf):
                out.append(" ".join(w[:-1] + [last[: -len(suf)] + rep]))
                if suf in ("ovej", "skej", "ckej"):
                    break
    res = []
    for o in out:
        if o and o not in res:
            res.append(o)
    return res[:3]


def simplify(g):
    def rnd(c):
        return [[round(x, 5), round(y, 5)] for x, y in c]
    t = g.get("type")
    if t == "LineString":
        return {"type": t, "coordinates": rnd(g["coordinates"])}
    if t == "MultiLineString":
        return {"type": t, "coordinates": [rnd(l) for l in g["coordinates"]]}
    if t == "Polygon":
        return {"type": t, "coordinates": [rnd(g["coordinates"][0])]}
    if t == "MultiPolygon":
        return {"type": t, "coordinates": [[rnd(p[0])] for p in g["coordinates"]]}
    return None


class Geo:
    def __init__(self):
        self.c = load_json(GEO_FILE, {})
        self.calls = 0

    def query(self, k, params):
        if k in self.c:
            return self.c[k]
        if self.calls >= getattr(config, "MAX_GEOKODOVANI_NA_BEH", 400):
            return None
        params = dict(params, format="jsonv2", limit=1, countrycodes="sk",
                      polygon_geojson=1, polygon_threshold=0.00004)
        raw = fetch("https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(params),
                    delay=1.2, tries=3, ua=NOMINATIM_UA)
        self.calls += 1
        if raw is None:
            return None
        res = None
        try:
            arr = json.loads(raw)
            if arr:
                a = arr[0]
                lat, lon = float(a["lat"]), float(a["lon"])
                if 47.98 < lat < 48.30 and 16.90 < lon < 17.30:
                    res = {"lat": round(lat, 6), "lon": round(lon, 6)}
                    if a.get("geojson") and a["geojson"].get("type") != "Point":
                        res["g"] = simplify(a["geojson"])
        except Exception:
            return None
        self.c[k] = res
        return res

    def street(self, street, district):
        for v in street_variants(street):
            for d in ([district, None] if district else [None]):
                city = f"Bratislava-{d}" if d else "Bratislava"
                k = "s|" + key(v) + "|" + key(d or "")
                r = self.query(k, {"street": v, "city": city})
                if r:
                    return k, r
        return None, None

    def road_at(self, lat, lon):
        """Názov ulice na danom bode (spätné hľadanie v OpenStreetMap)."""
        k = f"r|{lat:.5f},{lon:.5f}"
        if k in self.c:
            return self.c[k]
        if self.calls >= getattr(config, "MAX_GEOKODOVANI_NA_BEH", 400):
            return None
        raw = fetch("https://nominatim.openstreetmap.org/reverse?" + urllib.parse.urlencode(
            {"lat": lat, "lon": lon, "zoom": 17, "format": "jsonv2"}), delay=1.2, tries=3, ua=NOMINATIM_UA)
        self.calls += 1
        if raw is None:
            return None
        try:
            road = (json.loads(raw).get("address") or {}).get("road") or ""
        except Exception:
            return None
        self.c[k] = road
        return road

    def district(self, d):
        k = "d|" + key(d)
        return k, self.query(k, {"q": f"Bratislava-{d}, Bratislava, Slovensko"})


def _lines(g):
    if not g:
        return []
    t, c = g.get("type"), g.get("coordinates")
    if t == "LineString":
        return [c]
    if t == "MultiLineString":
        return c
    if t == "Polygon":
        return [c[0]]
    if t == "MultiPolygon":
        return [p[0] for p in c]
    return []


def _seglen(a, b):
    return math.hypot((b[0] - a[0]) * 0.67, b[1] - a[1])  # lon škálovaná na 48° šírky


def point_along(g, frac):
    """Bod v danom zlomku dĺžky ulice (rozostúpi byty po ulici)."""
    segs = [(a, b) for l in _lines(g) for a, b in zip(l, l[1:])]
    total = sum(_seglen(a, b) for a, b in segs)
    if not total:
        return None
    goal = total * (0.08 + 0.84 * frac)
    for a, b in segs:
        L = _seglen(a, b)
        if goal <= L:
            f = goal / L if L else 0
            return a[1] + (b[1] - a[1]) * f, a[0] + (b[0] - a[0]) * f
        goal -= L
    a = segs[-1][1]
    return a[1], a[0]


def snap(g, lat, lon):
    """Najbližší bod na ulici k GPS bodu z inzerátu."""
    best, bd = None, 9e9
    for l in _lines(g):
        for a, b in zip(l, l[1:]):
            ax, ay, bx, by = a[0] * 0.67, a[1], b[0] * 0.67, b[1]
            px, py = lon * 0.67, lat
            dx, dy = bx - ax, by - ay
            f = max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy or 1)))
            qx, qy = ax + f * dx, ay + f * dy
            d = math.hypot(px - qx, py - qy)
            if d < bd:
                bd, best = d, (qy, qx / 0.67)
    return best, bd * 111000


def _jitter(seed, r):
    h = int(hashlib.md5(seed.encode()).hexdigest()[:8], 16)
    ang = (h % 3600) / 3600 * 2 * math.pi
    dist = (0.35 + ((h >> 12) % 1000) / 1000 * 0.65) * r
    return dist * math.cos(ang), dist * math.sin(ang) * 1.5


def locate(it, geo):
    gps = it.get("gps")
    st = (it.get("street") or "").strip()
    if st and len(st) > 2 and not norm(st).startswith(("bratislava", "okres")):
        k, r = geo.street(st, it.get("district"))
        if r:
            g = r.get("g")
            pos = None
            if gps and g:
                p, dist = snap(g, gps[0], gps[1])
                if p and dist < 400:  # GPS bod sedí k ulici -> daj byt na ulicu vedľa neho
                    pos = p
                else:  # iný úsek dlhej ulice, alebo zlý GPS bod? over spätne
                    road = geo.road_at(gps[0], gps[1])
                    want = street_variants(st)[0]
                    if road and key(road)[:6] == key(want)[:6]:
                        pos = (gps[0], gps[1])
            if not pos and gps and not g:
                pos = (gps[0], gps[1])
            if not pos and g:
                h = int(hashlib.md5(it["id"].encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
                pos = point_along(g, h)
            if not pos:
                dy, dx = _jitter(it["id"], 0.00025)
                pos = (r["lat"] + dy, r["lon"] + dx)
            it.update(lat=round(pos[0], 6), lon=round(pos[1], 6), prec="ulica", skey=k)
            return
    if gps and gps[2] <= 500:
        it.update(lat=gps[0], lon=gps[1], prec="ulica", skey=None)
        return
    if it.get("district") in DISTRICT_CENTER:
        c = DISTRICT_CENTER[it["district"]]
        dy, dx = _jitter(it["id"], c[2])
        it.update(lat=round(c[0] + dy, 6), lon=round(c[1] + dx, 6), prec="štvrť", skey=None)
        return
    it.update(lat=None, lon=None, prec=None, skey=None)


PLACE_VER = 5
# približný stred obytnej časti každej mestskej časti (lat, lon, rozptyl)
DISTRICT_CENTER = {
    "Staré Mesto": (48.1462, 17.1080, 0.0025), "Ružinov": (48.1545, 17.1640, 0.006),
    "Vrakuňa": (48.1300, 17.2230, 0.004), "Podunajské Biskupice": (48.1230, 17.2090, 0.004),
    "Nové Mesto": (48.1700, 17.1320, 0.005), "Rača": (48.2050, 17.1440, 0.004),
    "Vajnory": (48.2070, 17.2060, 0.003), "Karlova Ves": (48.1560, 17.0600, 0.004),
    "Dúbravka": (48.1860, 17.0430, 0.004), "Lamač": (48.1950, 17.0520, 0.003),
    "Devín": (48.1760, 16.9850, 0.003), "Devínska Nová Ves": (48.2090, 16.9800, 0.004),
    "Záhorská Bystrica": (48.2370, 17.0420, 0.003), "Petržalka": (48.1150, 17.1130, 0.007),
    "Jarovce": (48.0660, 17.1110, 0.003), "Rusovce": (48.0540, 17.1480, 0.003),
    "Čunovo": (48.0310, 17.2010, 0.003),
}
DETAIL_FIELDS = ["gps", "floor_d", "floors", "elevator", "construction", "year", "ownership", "pc", "etxt"]

# ── Energie pri prenájme ────────────────────────────────────────────────────
_EKEY = re.compile(r"energ|zaloh|poplat|sluzb|v cene|vratane|naklad|spolu|celkov|\+")


def energy_snippets(text):
    """Z celého popisu vyberie len vety o cene / energiách (aby sa nemusel ukladať celý text)."""
    t = re.sub(r"\s+", " ", text or "")
    n = norm(t)
    parts, end = [], -1
    for m in re.finditer(r"energ|zaloh\w* na|poplatk|sluzby spojen|v cene|vratane|naklady", n):
        a, b = max(m.start() - 90, end), m.end() + 110
        if a < b:
            parts.append(t[a:b])
            end = b
    return " … ".join(parts)[:700]


_E_AMOUNT = [
    # „energie 150 €", „energie a správcovské poplatky: 150 €", „zálohy na energie cca 120 eur"
    re.compile(r"(?<!s )(?<!so )(?<!vratane )(?<!bez )(?:energi\w*|zaloh\w* na (?:energi|sluzb|byv)\w*|sluzb\w* spojen\w*(?: s uzivanim\w*)?(?: bytu)?"
               r"|poplatk\w* (?:za|na) (?:sluzb|energi|byt)\w*|spravcovsk\w* poplatk\w*|mesacn\w* poplatk\w*)"
               r"(?:(?!spolu|celk|najom|najm|internet|tv\b|=|vratane)[^0-9\n€]){0,45}?(\d{2,3}(?:[.,]\d{1,2})?)\s*(?:€|eur|,-|e\b)"),
    # „+ energie 235" (bez €)
    re.compile(r"\+\s*(?:zalohy na |cca )?energi\w*\s*(?:cca|vo vyske|:|-)?\s*(\d{2,3})\b(?!\s*m)"),
    # „+ 150 € energie", „500 + 200 energie"
    re.compile(r"(?:\+|plus)\s*(?:cca\s*)?(\d{2,3})\s*(?:€|eur\w*|,-)?\s*(?:/\s*mes\w*\s*|mesacne\s*)?(?:za\s*|na\s*)?"
               r"(?:energi|zaloh|sluzb|poplat|en\.)"),
]
# celková suma vrátane energií: energie = celkom − nájom
_E_TOTAL = re.compile(r"(?:s energiami|vratane energii|so vsetkymi poplatkami|\bspolu\b|\bcelkom\b|celkov\w* (?:cena|naklad\w*|suma|mesacn\w*))"
                      r"[^0-9\n€]{0,40}?(\d{3,4})\s*(?:€|eur)")
_E_TOTAL2 = re.compile(r"(\d{3,4})\s*(?:€|eur\w*)(?:\s*/\s*mes\w*|\s*mesacne)?\s*,?\s*(?:aj )?(?:vratane (?:vsetkych )?energii|s energiami|so vsetkymi poplatkami)")
_E_INC = re.compile(r"vratane (?:vsetkych )?(?:energi|poplatkov|nakladov|zaloh|sluzieb)|energie (?:su )?(?:uz )?(?:v cene|zahrnut)"
                    r"|v cene (?:su |je |aj )?(?:vsetky )?(?:energi|poplatky|zalohy)|cena (?:je )?(?:aj )?s energiami"
                    r"|(?:cena|najom\w*) (?:aj )?(?:so? )?vsetk\w* (?:poplatk|energi)|vsetko v cene|vratane energii"
                    r"|so? vsetkymi (?:poplatkami|energiami)|all inclusive|bez dalsich poplatkov|ziadne dalsie poplatky")
_E_SPOTR = re.compile(r"(?:energi\w*|elektrin\w*) (?:podla|na zaklade) (?:skutocnej )?spotreby")


def energy_from(it):
    """(suma, v_cene, zdroj) – zdroj 'portal' | 'text' | None."""
    pc = it.get("pc")
    if pc and (pc[0] or pc[1]):
        v = pc[0] if pc[0] and 40 <= pc[0] <= 800 else None
        if v or (pc[1] and not pc[0]):
            return v, bool(pc[1] and not v), "portal"
    t = norm(f"{it.get('title', '')} . {it.get('desc', '')} . {it.get('etxt', '')}")
    price = it.get("price") or 0
    for rx in (_E_AMOUNT[2], _E_AMOUNT[1], _E_AMOUNT[0]):
        for m in rx.finditer(t):
            v = float(m.group(1).replace(",", "."))
            if 40 <= v <= 700 and abs(v - price) > 1 and (not price or v < 0.8 * price):
                return v, False, "text"
    for m in list(_E_TOTAL.finditer(t)) + list(_E_TOTAL2.finditer(t)):
        diff = float(m.group(1)) - price
        if price and 40 <= diff <= 700 and diff < 0.8 * price:
            return diff, False, "text"
    if _E_INC.search(t):
        return None, True, "text"
    return None, False, None


# ── Vlastnosti z textu ──────────────────────────────────────────────────────
WARN = [
    (r"podiel|spoluvlastn", "spoluvlastnícky podiel"),
    (r"drazb|exekuc", "dražba"),
    (r"nebytov|atelier|kolaudovan\w* ako|nie je byt", "nebytový priestor"),
    (r"rezervovan", "rezervované"),
    (r"druzstev|bez listu vlastn|nie je v osobnom", "družstevný / nie osobné vl."),
    (r"podkrov|mansard", "podkrovie"),
]
PLUS = [
    (r"balkon|lodzi|loggi|teras", "balkón"),
    (r"parkovac|garaz|statie", "parkovanie"),
    (r"vytah", "výťah"),
    (r"pivnic|kobk", "pivnica"),
    (r"tich|vnutroblok", "tichá lokalita"),
    (r"zateplen|revitaliz", "zateplený dom"),
    (r"bez provizi|bez rk\b|priamo od majitel|sukromn\w* predaj|nie som rk", "bez RK"),
]


def enrich(it):
    t = norm(f"{it.get('title', '')} {it.get('desc', '')}")
    it["rooms"] = rooms_from(it.get("kind") or "") if rooms_from(it.get("kind") or "") is not None else rooms_from(f"{it.get('title', '')} {it.get('desc', '')[:300]}")
    it["cond"] = classify_condition(f"{it.get('title', '')} {it.get('desc', '')}", it.get("state", ""))
    it["warn"] = [lab for rx, lab in WARN if re.search(rx, t)]
    it["plus"] = [lab for rx, lab in PLUS if re.search(rx, t)]
    if it.get("private"):
        it["plus"] = sorted(set(it["plus"]) | {"bez RK"})
    m = re.search(r"\b(\d{1,2})\s*\.\s*(?:poschod|posch|p\.|nadzem)", t) or re.search(r"\bposchodie\s*:?\s*(\d{1,2})\b", t)
    if isinstance(it.get("floor_d"), int):
        it["floor"] = it["floor_d"]
    else:
        it["floor"] = int(m.group(1)) if m else (0 if re.search(r"prizem", t) else None)
    if it["floor"] == 0 or re.search(r"suterenn\w* byt|byt v suterene|prizemn\w* byt|byt (?:je )?na prizemi", t):
        it["warn"].insert(0, "prízemie/suterén")
    if RENT:
        if it.get("price") and not (PRICE_FLOOR <= it["price"] <= 6000):
            it["price"] = None
    elif it.get("price") and it["price"] < getattr(config, "CENA_MIN_ROZUMNA", 30000):
        it["price"] = None  # prenájom, záloha alebo podiel omylom medzi predajmi
    if it.get("area") and not (12 <= it["area"] <= 200):
        it["area"] = None
    if RENT:
        it["ppm"] = round(it["price"] / it["area"], 1) if it.get("price") and it.get("area") else None
        it["energy"], it["einc"], it["esrc"] = energy_from(it)
    else:
        it["ppm"] = round(it["price"] / it["area"]) if it.get("price") and it.get("area") else None


# ── Databáza ────────────────────────────────────────────────────────────────
def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data, pretty=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        if pretty:
            json.dump(data, f, ensure_ascii=False, indent=1)
        else:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def load_db():
    d = load_json(DB_FILE, {})
    if isinstance(d, list):  # starý formát (zoznam z poslednej verzie bota)
        return {"items": {}, "runs": []}
    d.setdefault("items", {})
    d.setdefault("runs", [])
    return d


def days_since(iso):
    try:
        d = datetime.datetime.fromisoformat(iso)
        if d.tzinfo is None:
            d = d.replace(tzinfo=UTC)
        return (NOW - d).total_seconds() / 86400
    except Exception:
        return 999


def mark_duplicates(items):
    """Ten istý byt na viacerých portáloch: rovnaká plocha, cena (±1 %) a mestská časť."""
    rank = {"nehnutelnosti": 0, "topreality": 1, "bazos": 2}
    live = [i for i in items.values() if not i.get("gone") and i.get("price") and i.get("area")]
    for i in items.values():
        i.pop("dup", None)
        i.pop("also", None)
    groups = {}
    for i in live:
        groups.setdefault((round(i["area"]), i.get("district") or ""), []).append(i)
    for g in groups.values():
        g.sort(key=lambda x: (rank.get(x["portal"], 9), x["first"]))
        for a_i, a in enumerate(g):
            if a.get("dup"):
                continue
            for b in g[a_i + 1:]:
                if b.get("dup") or b["portal"] == a["portal"]:
                    continue
                sa, sb = key(a.get("street") or ""), key(b.get("street") or "")
                if sa and sb and sa[:6] != sb[:6]:
                    continue
                if abs(a["price"] - b["price"]) <= 0.012 * a["price"]:
                    b["dup"] = a["id"]
                    if not any(x["portal"] == b["portal"] for x in a.get("also", [])):
                        a.setdefault("also", []).append({"portal": b["portal"], "url": b["url"]})
                    a["first"] = min(a["first"], b["first"])


# ── E-mail ──────────────────────────────────────────────────────────────────
COND_LABEL = {"povodny": "Pôvodný stav", "neznamy": "Stav neuvedený",
              "rekonstruovany": "Zrekonštruovaný", "novostavba": "Novostavba"}


def fmt_eur(v):
    return f"{int(v):,} €".replace(",", " ") if v else "Cena dohodou"


def send_email(new_listings, site_url):
    user, password = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASS")
    mail_to = os.environ.get("MAIL_TO") or user
    if not (user and password and mail_to):
        log("ℹ E-mail preskočený (nie sú nastavené SMTP tajomstvá).")
        return
    if not new_listings:
        return
    rows = ""
    for it in new_listings:
        img = f'<img src="{html.escape(it["image"])}" width="120" style="border-radius:6px;display:block">' if it.get("image") else ""
        meta = " · ".join(x for x in [
            f'{it["area"]:g} m²' if it.get("area") else "",
            f'{it["ppm"]:,} €/m²'.replace(",", " ") if it.get("ppm") else "",
            ", ".join(x for x in [it.get("street"), it.get("district")] if x),
            COND_LABEL.get(it["cond"], ""), PORTAL_LABEL.get(it["portal"], "")] if x)
        rows += f"""<tr><td style="padding:10px 10px 10px 0;border-bottom:1px solid #eee;vertical-align:top">{img}</td>
        <td style="padding:10px 0;border-bottom:1px solid #eee;vertical-align:top">
        <div style="font-size:18px;font-weight:bold">{fmt_eur(it.get("price"))}</div>
        <a href="{html.escape(it['url'])}" style="color:#0b57d0">{html.escape(it['title'])}</a><br>
        <small style="color:#555">{html.escape(meta)}</small></td></tr>"""
    link = f'<p><a href="{site_url}#{urllib.parse.quote(new_listings[0]["id"])}">Otvoriť na mape</a></p>' if site_url else ""
    body = f"""<html><body style="font-family:Arial,sans-serif;max-width:640px">
    <h2>{len(new_listings)} {'nový byt' if len(new_listings) == 1 else 'nové byty' if len(new_listings) < 5 else 'nových bytov'} v Bratislave</h2>
    {link}<table style="border-collapse:collapse;width:100%">{rows}</table>
    <p style="color:#999;font-size:12px">Realitný bot · kontroluje portály každú hodinu</p></body></html>"""
    msg = MIMEText(body, "html", "utf-8")
    msg["Subject"] = f"{len(new_listings)}× nový byt v Bratislave (do {config.EMAIL_MAX // 1000}k €)"
    msg["From"], msg["To"] = user, mail_to
    try:
        with smtplib.SMTP_SSL(os.environ.get("SMTP_HOST", "smtp.gmail.com"),
                              int(os.environ.get("SMTP_PORT", "465")), timeout=30) as s:
            s.login(user, password)
            s.sendmail(user, [mail_to], msg.as_string())
        log(f"✅ E-mail odoslaný ({len(new_listings)} nových).")
    except Exception as e:
        log(f"⚠ E-mail zlyhal: {e}")


# ── Dáta pre stránku ────────────────────────────────────────────────────────
WEB_FIELDS = ["id", "portal", "url", "title", "price", "area", "ppm", "rooms", "floor", "cond",
              "street", "district", "lat", "lon", "prec", "skey", "image", "warn", "plus",
              "private", "seller", "first", "gone", "hist", "also",
              "floors", "elevator", "construction", "year", "ownership", "energy", "einc", "esrc"]


def build_web_data(db, geo):
    items = [i for i in db["items"].values() if not i.get("dup")]
    items = [i for i in items if not i.get("gone") or days_since(i["gone"]) <= 14]
    out = []
    streets = {}
    for i in items:
        r = {k: i.get(k) for k in WEB_FIELDS if i.get(k) not in (None, "", [], False)}
        r["desc"] = (i.get("desc") or "")[:280]
        out.append(r)
        sk = i.get("skey")
        if sk and sk not in streets and (geo.c.get(sk) or {}).get("g"):
            streets[sk] = geo.c[sk]["g"]
    out.sort(key=lambda x: x.get("first", ""), reverse=True)
    if RENT:
        # odhad energií tam, kde ich inzerát neuvádza: medián €/m² z inzerátov, ktoré ich uvádzajú
        pm = sorted(i["energy"] / i["area"] for i in out if i.get("energy") and i.get("area") and not i.get("gone"))
        flat = sorted(i["energy"] for i in out if i.get("energy") and not i.get("gone"))
        med_pm = pm[len(pm) // 2] if pm else 3.0
        med_flat = flat[len(flat) // 2] if flat else 150
        for i in out:
            if not i.get("energy") and not i.get("einc"):
                e = i["area"] * med_pm if i.get("area") else med_flat
                i["eest"] = int(round(max(60, min(e, 350)) / 5) * 5)
    return {
        "updated": NOW_ISO,
        "config": {
            "mode": "rent" if RENT else "sale",
            "cenaMax": PRICE_MAX, "sliderMin": getattr(config, "SLIDER_MIN", 0),
            "sliderMax": PRICE_MAX if RENT else getattr(config, "SLIDER_DEFAULT_MAX", config.CENA_MAX),
            "stavMode": getattr(config, "STAV_MODE", "rozumny") if config.FILTROVAT_STAV else "vsetko",
        },
        "runs": db["runs"][-48:],
        "seeded": db.get("seeded", ""),
        "items": out,
        "streets": streets,
    }


# ── Hlavný beh ──────────────────────────────────────────────────────────────
def main():
    log(f"▶ Realitný bot štartuje… ({'prenájom' if RENT else 'predaj'})")
    db = load_db()
    last_full = max([r["at"] for r in db["runs"] if r.get("full")] or [""])
    full = ("--full" in sys.argv or not last_full
            or days_since(last_full) * 24 >= getattr(config, "PLNY_ZBER_KAZDYCH_HODIN", 6) - 0.25)
    items = db["items"]
    seen = load_json(SEEN_FILE, {})
    geo = Geo()
    full = full or not items
    log(f"  režim: {'plný zber' if full else 'rýchla kontrola najnovších'}")

    found, complete = {}, set()
    for name, enabled in config.PORTALY.items():
        if not enabled or name not in PORTALS:
            continue
        only = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--only=")]
        if only and name not in only[0].split(","):
            continue
        log(f"→ {PORTAL_LABEL[name]}")
        try:
            got, ok = crawl(name, PORTALS[name], items, full)
        except Exception as e:
            log(f"   ⚠ {name} zlyhal: {e}")
            got, ok = [], False
        kept = 0
        for it in got:
            text = f"{it['title']} {it.get('kind', '')} {it['desc'][:400]}"
            if not in_city(it["location"] or "") or not matches_type(text):
                continue
            if (NOT_RENT if RENT else NOT_SALE).search(norm(it["title"])):
                continue
            if it["price"] and (it["price"] > PRICE_MAX or it["price"] < PRICE_MIN):
                continue
            found[it["id"]] = it
            kept += 1
        log(f"   stiahnutých {len(got)}, vyhovuje {kept}")
        if ok:
            complete.add(name)

    new_ids = []
    for iid, it in found.items():
        old = items.get(iid)
        if old:
            it["first"] = old.get("first", NOW_ISO)
            hist = old.get("hist") or []
            if it.get("price") and (not hist or hist[-1][1] != it["price"]):
                hist.append([NOW_ISO[:10], it["price"]])
            it["hist"] = hist
            for k in DETAIL_FIELDS + ["detail"]:
                if k in old and k not in it:
                    it[k] = old[k]
            if old.get("prec") and old.get("street") == it.get("street") and old.get("placed") == PLACE_VER:
                for k in ("lat", "lon", "prec", "skey", "placed"):
                    it[k] = old.get(k)
        else:
            it["first"] = seen.get(iid, NOW_ISO)
            it["hist"] = [[NOW_ISO[:10], it["price"]]] if it.get("price") else []
            if iid not in seen:
                new_ids.append(iid)
        it["last"] = NOW_ISO[:10]
        if RENT and len(it.get("desc") or "") > 500 and not it.get("etxt"):
            it["etxt"] = energy_snippets(it["desc"])
        it["desc"] = (it.get("desc") or "")[:500]
        enrich(it)
        items[iid] = it

    # detaily z nehnutelnosti.sk (GPS, poschodie…) – postupne, max N za beh
    # pri prenájme aj TopReality a Bazoš (celý popis kvôli energiám)
    todo = [i for i in items.values() if (i["portal"] == "nehnutelnosti" or RENT) and not i.get("detail")
            and not i.get("gone") and not i.get("dup")]
    todo.sort(key=lambda i: i.get("first", ""), reverse=True)
    for i in todo[:getattr(config, "MAX_DETAILOV_NA_BEH", 400)]:
        if time_up(0.8):
            log("   ⏱ detaily: dochádza čas, zvyšok nabudúce")
            break
        d = nn_detail(i["url"]) if i["portal"] == "nehnutelnosti" else text_detail(i)
        if d is None:
            continue
        i.update(d)
        i["detail"] = NOW_ISO[:10]
        i["placed"] = None
        enrich(i)
    log(f"   detailov inzerátov: {min(len(todo), getattr(config, 'MAX_DETAILOV_NA_BEH', 400))}")
    # znovu rozmiestni byty, ktoré ešte nemajú polohu podľa aktuálnej verzie
    for i in items.values():
        if i.get("placed") != PLACE_VER and not i.get("gone"):
            if time_up(0.93):
                break
            locate(i, geo)
            if i.get("prec"):
                i["placed"] = PLACE_VER

    # zmiznuté inzeráty (len po kompletnom prejdení portálu)
    for iid, it in list(items.items()):
        if iid in found:
            continue
        if it["portal"] in complete and not it.get("gone"):
            it["gone"] = NOW_ISO
        if days_since(it.get("last", NOW_ISO)) > 60:
            del items[iid]
    # doplň polohu tým, ktorým chýba (napr. po výpadku geokódovania)
    for it in items.values():
        if not it.get("prec") and not it.get("gone"):
            if time_up(0.93):
                break
            locate(it, geo)
    mark_duplicates(items)

    if not db.get("seeded") and len(new_ids) > 40 and len(new_ids) >= len(found) * 0.9:
        db["seeded"] = NOW_ISO  # prvé naplnenie: tieto byty neoznačuj ako „nové"
    db["runs"].append({"at": NOW_ISO, "full": full, "found": len(found), "new": len(new_ids)})
    db["runs"] = db["runs"][-200:]
    db["updated"] = NOW_ISO
    for iid in new_ids:
        seen[iid] = NOW_ISO
    db["items"] = dict(sorted(items.items()))
    save_json(DB_FILE, db)
    save_json(SEEN_FILE, seen, pretty=True)
    save_json(GEO_FILE, geo.c)
    save_json(WEB_DATA, build_web_data(db, geo))

    live = [i for i in items.values() if not i.get("gone") and not i.get("dup")]
    log(f"★ Aktívnych inzerátov: {len(live)} (na mape {sum(1 for i in live if i.get('lat'))}), "
        f"nových: {len(new_ids)}, geokódovaní: {geo.calls}")

    email_max = getattr(config, "EMAIL_MAX", config.CENA_MAX)
    to_mail = [items[i] for i in new_ids if not items[i].get("dup")
               and passes_condition(items[i]["cond"])
               and (items[i].get("price") is None or items[i]["price"] <= email_max)]
    if RENT and not getattr(config, "EMAIL_PRENAJOM", False):
        log("ℹ Prenájom: e-maily vypnuté (config.EMAIL_PRENAJOM).")
    elif len(to_mail) > 40:  # prvý beh / dlhý výpadok — neposielaj stovky naraz
        log(f"ℹ {len(to_mail)} nových naraz — e-mail preskočený (prvé naplnenie databázy).")
    else:
        send_email(to_mail, getattr(config, "STRANKA_URL", ""))
    log("✔ Hotovo.")


if __name__ == "__main__":
    main()
