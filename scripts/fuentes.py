"""Fuentes que no son TCGdex, para que lo nuevo entre sin esperarle.

- Limitless (limitlesstcg.com): lista de expansiones (aquí y en Japón) con su fecha, y la lista de cartas de cada una
  en cada idioma (número, nombre, tipo y rareza). Las imágenes, en su almacén (las de aquí en seis idiomas).
  · Japonesas que TCGdex aún no tiene (Aura Seeker, M7): se montan enteras desde Limitless.
  · Cartas que le faltan a una expansión de TCGdex (promos MEP 111-118): se añaden.
- Cardmarket y WikiDex: solo para avisar de lo que ha salido y aún no tenemos (McDonald's 2026).

Regla: una carta nueva solo entra si tiene su imagen de verdad (la suya, en al menos un idioma). Las que no, se
quedan esperando y salen en el informe del día.
"""
import datetime as dt
import functools
import html
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

WEB = "https://limitlesstcg.com"
IMG = "https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com"
UA = {"User-Agent": "Mozilla/5.0 (tradeo-precios; +https://github.com/SergiosDiaz/tradeo-precios)"}
IDIOMAS = ("es", "en", "fr", "de", "it", "pt")
LETRA = {"G": "Grass", "R": "Fire", "W": "Water", "L": "Lightning", "P": "Psychic", "F": "Fighting",
         "D": "Darkness", "M": "Metal", "C": "Colorless", "N": "Dragon", "Y": "Fairy"}
DIAS_NUEVA = 120   # una expansión de Limitless que salió hace menos de esto (o aún no ha salido) se mira cada día
WORKERS = 8


def pagina(url, intentos=3):
    """Texto de una página, o None si no existe o no responde."""
    for i in range(intentos):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                return None
        except Exception:
            pass
        time.sleep(3 * (i + 1))
    return None


def existe(url):
    """True si la imagen existe (se piden solo los primeros bytes)."""
    try:
        req = urllib.request.Request(url, headers={**UA, "Range": "bytes=0-1023"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status in (200, 206)
    except Exception:
        return False


def plano(t):
    t = unicodedata.normalize("NFD", (t or "").lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", t)


def _filas(texto):
    """Filas de las tablas de una página: [(celdas de texto, enlaces)]."""
    out = []
    for fila in re.findall(r"<tr[^>]*>(.*?)</tr>", texto or "", re.S):
        celdas = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", c)).split())
                  for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", fila, re.S)]
        if celdas:
            out.append((celdas, re.findall(r'href="([^"]+)"', fila)))
    return out


def _fecha(texto):
    try:
        return dt.datetime.strptime(texto.strip(), "%d %b %y").date().isoformat()
    except ValueError:
        return None


def expansiones(japon=False):
    """Expansiones de Limitless: [{code, name, fecha}] (de la más nueva a la más antigua). [] si no responde."""
    texto = pagina(f"{WEB}/cards/jp" if japon else f"{WEB}/cards")
    out = []
    for celdas, enlaces in _filas(texto):
        m = next((re.fullmatch(r"/cards/(?:jp/)?([A-Za-z0-9-]+)", e) for e in enlaces
                  if re.fullmatch(r"/cards/(?:jp/)?([A-Za-z0-9-]+)", e)), None)
        if not m or len(celdas) < 2:
            continue
        code = m.group(1)
        nombre = celdas[0][: -len(code)].strip() if celdas[0].endswith(" " + code) else celdas[0]
        out.append({"code": code, "name": nombre, "fecha": _fecha(celdas[1])})
    return out


@functools.lru_cache(maxsize=None)
def cartas(code, idioma):
    """Cartas de una expansión de Limitless en un idioma («jp» para las japonesas): {número sin ceros: {name, tipo,
    rareza}}. {} si no la tiene."""
    if idioma == "jp":
        url = f"{WEB}/cards/jp/{code}?display=list"
    elif idioma == "en":
        url = f"{WEB}/cards/{code}?display=list"
    else:
        url = f"{WEB}/cards/{idioma}/{code}?display=list"
    out = {}
    for celdas, _ in _filas(pagina(url)):
        if len(celdas) >= 5 and celdas[0] == code and celdas[1]:
            out[celdas[1].lstrip("0") or "0"] = {"name": celdas[2], "tipo": celdas[3], "rareza": celdas[4]}
    return out   # (no se modifica: lo comparten todas las llamadas)


def tipo(texto):
    """«G Basic» -> «Grass»; «Supporter», «Item», «Stadium», «Pokémon Tool» -> «Trainer»; energías -> «Energy»."""
    t = (texto or "").split()
    if t and t[0] in LETRA:
        return LETRA[t[0]]
    if "Energy" in (texto or ""):
        return "Energy"
    return "Trainer" if t else None


def imagen(code, num, idioma):
    """(pequeña, grande) de una carta en el almacén de Limitless. idioma: «jp» o uno de IDIOMAS."""
    n = num.lstrip("0") or "0"
    if idioma == "jp":
        base = f"{IMG}/tpc/{code}/{code}_{n}_R_JP"
    else:
        base = f"{IMG}/tpci/{code}/{code}_{n.zfill(3) if n.isdigit() else n}_R_{idioma.upper()}"
    return base + "_SM.png", base + "_LG.png"


# ---------- japonesas que TCGdex aún no tiene ----------

def japonesas_nuevas(conocidas, publicadas_ayer, hoy, rareza, tipo_es, alias_de, serie_de):
    """Las expansiones japonesas recientes de Limitless que TCGdex no tiene.

    conocidas: códigos que TCGdex ya tiene (sin «ja-»). publicadas_ayer: ids de carta del índice de ayer.
    rareza(texto en inglés) -> la de aquí; tipo_es(inglés) -> el de aquí; alias_de(nombre japonés) -> nombre en
    español para buscarla; serie_de(código) -> serie.
    Devuelve (fichas listas para publicar, expansiones que esperan [{id, name, fecha, cartas, con_imagen, motivo}])."""
    fichas, esperan = [], []
    limite = (dt.date.fromisoformat(hoy) - dt.timedelta(days=DIAS_NUEVA)).isoformat()
    for e in expansiones(japon=True):
        if e["code"] in conocidas or not e["fecha"] or e["fecha"] < limite:
            continue
        sid = "ja-" + e["code"]
        lista = {n: d for n, d in cartas(e["code"], "jp").items() if tipo(d["tipo"]) != "Energy"}   # sin energías
        if not lista:
            esperan.append({"id": sid, "name": e["name"], "fecha": e["fecha"], "cartas": 0, "con_imagen": 0,
                            "motivo": "Limitless aún no tiene la lista de cartas", "fuente": "Limitless"})
            continue
        nums = sorted(lista, key=lambda n: (not n.isdigit(), int(n) if n.isdigit() else 0, n))
        with ThreadPoolExecutor(WORKERS) as ex:
            hay = dict(zip(nums, ex.map(lambda n: existe(imagen(e["code"], n, "jp")[1]), nums)))
        con = [n for n in nums if hay[n]]
        ya = any(f"{sid}-{n.zfill(3) if n.isdigit() else n}" in publicadas_ayer for n in nums)
        if not con or (len(con) < len(nums) and not ya):
            # Aún no: o no hay ninguna imagen, o faltan (la primera vez entra completa).
            esperan.append({"id": sid, "name": e["name"], "fecha": e["fecha"], "cartas": len(nums),
                            "con_imagen": len(con), "motivo": "esperando imágenes", "fuente": "Limitless"})
            continue
        cards = []
        for n in con:
            d = lista[n]
            num = n.zfill(3) if n.isdigit() else n
            small, big = imagen(e["code"], n, "jp")
            c = {"id": f"{sid}-{num}", "num": num, "name": d["name"], "rarity": rareza(d["rareza"]),
                 "type": tipo_es(tipo(d["tipo"])), "set": sid, "img": small, "imgHi": big, "alts": None,
                 "price": None, "p1": None, "p7": None, "p30": None, "cm": None, "artist": None}
            alias = alias_de(d["name"])
            if alias:
                c["alias"] = alias
            cards.append(c)
        # Las secretas que Limitless aún no tiene (numeradas después de las normales), de Scrydex.
        try:
            ultima = max(int(n) for n in nums if n.isdigit())
            for n, d in sorted(scrydex_ja(e["code"], ultima + 1).items(), key=lambda x: int(x[0])):
                num = n.zfill(3)
                c = {"id": f"{sid}-{num}", "num": num, "name": d["name"], "rarity": rareza(d["rareza"]),
                     "type": tipo_es(d["tipo"]), "set": sid, "img": d["img"], "imgHi": d["imgHi"], "alts": None,
                     "price": None, "p1": None, "p7": None, "p30": None, "cm": None, "artist": d["artist"]}
                alias = alias_de(d["name"]) or d["en"]
                if alias:
                    c["alias"] = alias
                cards.append(c)
        except Exception as ex_:
            print(f"Scrydex {e['code']}: {ex_}")
        fichas.append({"id": sid, "name": e["name"], "serie": serie_de(e["code"]), "logo": None,
                       "official": len(nums), "lang": "ja", "cards": cards, "fuente": "limitless",
                       "fecha": e["fecha"], "faltan": [n for n in nums if not hay[n]]})
    return fichas, esperan


# ---------- Scrydex: las secretas japonesas que Limitless aún no tiene ----------

def scrydex_ja(code, desde):
    """Cartas de una expansión japonesa en Scrydex con número >= `desde` (las secretas, que Limitless suele tardar en
    tener): {número sin ceros: {name, en, tipo (inglés), rareza (inglés), artist, img, imgHi}}. Cada ficha trae los datos
    de la carta en japonés y en inglés."""
    sid = f"{code.lower()}_ja"
    texto = pagina(f"https://scrydex.com/pokemon/expansions/x/{sid}") or ""
    nums = sorted({int(n) for n in re.findall(re.escape(sid) + r"-(\d+)", texto) if int(n) >= desde})
    out = {}

    def una(n):
        t = pagina(f"https://scrydex.com/pokemon/cards/x/{sid}-{n}") or ""
        m = re.search(r'data-terminal-trigger-json-value="([^"]+)"', t)
        try:
            d = json.loads(html.unescape(m.group(1)))["data"] if m else None
        except (ValueError, KeyError):
            d = None
        if not d or not d.get("images"):
            return n, None
        en = (d.get("translation") or {}).get("en") or {}
        img = d["images"][0]
        sup = en.get("supertype") or ""
        tipo_en = (en.get("types") or [None])[0] or ("Energy" if sup == "Energy" else "Trainer" if sup == "Trainer" else None)
        return n, {"name": d.get("name"), "en": en.get("name"), "tipo": tipo_en, "rareza": en.get("rarity") or "",
                   "artist": d.get("artist"), "img": img.get("large"), "imgHi": img.get("large")}

    with ThreadPoolExecutor(4) as ex:
        for n, d in ex.map(una, nums):
            if d and d["tipo"] != "Energy":
                out[str(n)] = d
    return out


# ---------- cartas que le faltan a una expansión de TCGdex ----------

def huecos(set_id, code, cards, rareza, tipo_es):
    """Cartas que Limitless tiene y TCGdex no, en una expansión de aquí (`code`: su código en Limitless).
    Devuelve [(carta nueva sin imagen, nombre en inglés)] con el nombre en español; la imagen la pone imagenes.py."""
    es, en = cartas(code, "es"), cartas(code, "en")
    if not es:
        return []
    tenemos = {c["num"].lstrip("0") or "0" for c in cards}
    ancho = max((len(c["num"]) for c in cards if c["num"].isdigit()), default=3)
    promo = sum(1 for c in cards if c.get("rarity") == "Promo") > len(cards) / 2
    out = []
    for n, d in es.items():
        if n in tenemos or not n.isdigit() or tipo(d["tipo"]) == "Energy":   # sin energías
            continue
        num = n.zfill(ancho)
        out.append(({"id": f"{set_id}-{num}", "num": num, "name": d["name"],
                     "rarity": "Promo" if promo or not d["rareza"] else rareza(d["rareza"]),
                     "type": tipo_es(tipo(d["tipo"])), "set": set_id, "img": None, "imgHi": None, "alts": None,
                     "price": None, "p1": None, "p7": None, "p30": None, "cm": None, "artist": None},
                    (en.get(n) or {}).get("name") or d["name"]))
    return out


def nombres_es(code):
    """{número sin ceros: nombre en español} de Limitless (para las cartas que TCGdex solo tiene en inglés)."""
    return {n: d["name"] for n, d in cartas(code, "es").items()}


def idiomas_con_imagen(code, num):
    """Idiomas en que Limitless tiene la imagen grande de una carta."""
    with ThreadPoolExecutor(len(IDIOMAS)) as ex:
        hay = list(ex.map(lambda l: existe(imagen(code, num, l)[1]), IDIOMAS))
    return [l for l, h in zip(IDIOMAS, hay) if h]


# ---------- avisos: lo que ha salido y aún no tenemos ----------

def nuevas_en_limitless(abreviaturas, hoy):
    """Expansiones de aquí recientes (o que aún no han salido) de Limitless que TCGdex no tiene."""
    limite = (dt.date.fromisoformat(hoy) - dt.timedelta(days=60)).isoformat()
    return [{"code": e["code"], "name": e["name"], "fecha": e["fecha"], "fuente": "Limitless"}
            for e in expansiones() if e["fecha"] and e["fecha"] >= limite and e["code"] not in abreviaturas]


def nuevas_en_cardmarket(cat, usados, hoy, dias=60):
    """Expansiones de Cardmarket dadas de alta hace menos de `dias` y de las que no tenemos ninguna carta:
    [{expansion, cartas, fecha, ejemplos}]. Cardmarket no publica el nombre de la expansión: van ejemplos de cartas."""
    if not cat:
        return []
    limite = (dt.date.fromisoformat(hoy) - dt.timedelta(days=dias)).isoformat()
    out = []
    for exp, productos in cat.expansion.items():
        fechas = sorted(cat.producto[i].get("dateAdded", "")[:10] for i in productos)
        if len(productos) < 5 or not fechas or fechas[0] < limite or any(i in usados for i in productos):
            continue
        nombres = [cat.producto[i]["name"].split(" [")[0] for i in sorted(productos)]
        out.append({"expansion": exp, "cartas": len(productos), "fecha": fechas[0], "ejemplos": nombres[:6],
                    "fuente": "Cardmarket"})
    return sorted(out, key=lambda x: x["fecha"], reverse=True)


def nuevas_en_wikidex(nombres_nuestros, hoy, dias=60):
    """Páginas de expansiones de WikiDex creadas hace menos de `dias` que no son ninguna de las nuestras."""
    limite = (dt.date.fromisoformat(hoy) - dt.timedelta(days=dias)).isoformat()
    q = urllib.parse.urlencode({"action": "query", "list": "categorymembers", "cmtitle": "Categoría:Expansiones del JCC",
                                "cmsort": "timestamp", "cmdir": "desc", "cmlimit": "30", "cmprop": "title|timestamp",
                                "format": "json"})
    try:
        datos = json.loads(pagina(f"https://www.wikidex.net/api.php?{q}") or "{}")
    except ValueError:
        return []
    nuestros = {plano(n) for n in nombres_nuestros}
    out = []
    for m in (datos.get("query") or {}).get("categorymembers", []):
        if m["timestamp"][:10] < limite or m["title"].startswith("Usuario:"):
            continue
        nombre = re.sub(r"\s*\(TCG\)$", "", m["title"].split(": ")[-1])
        if plano(nombre) not in nuestros:
            out.append({"titulo": m["title"], "fecha": m["timestamp"][:10], "fuente": "WikiDex",
                        "url": "https://www.wikidex.net/wiki/" + urllib.parse.quote(m["title"].replace(" ", "_"))})
    return out


# ---------- McDonald's (y colecciones parecidas que no están ni en TCGdex ni en Limitless) ----------

TIPOS_WIKIDEX = {"planta": "Planta", "fuego": "Fuego", "agua": "Agua", "rayo": "Rayo", "psiquico": "Psíquica",
                 "lucha": "Lucha", "oscuro": "Oscura", "metalico": "Metálica", "incoloro": "Incolora",
                 "dragon": "Dragón", "hada": "Hada"}


def wikidex_lista(titulo):
    """Lista de cartas de una página de expansión de WikiDex: [(número, nombre, tipo de aquí)]. [] si no la tiene."""
    q = urllib.parse.urlencode({"action": "parse", "page": titulo, "prop": "wikitext", "format": "json"})
    try:
        texto = json.loads(pagina(f"https://www.wikidex.net/api.php?{q}") or "{}")["parse"]["wikitext"]["*"]
    except (ValueError, KeyError, TypeError):
        return []
    out = []
    for num, resto in re.findall(r"^\| *0*(\d{1,3})/\d{1,3} *\|\|([^\n]*)", re.sub(r"(?s)<!--.*?-->", "", texto), re.M):
        celdas = resto.split("||")
        m = re.search(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", celdas[0])
        nombre = (m.group(1) if m else celdas[0]).strip()
        t = re.search(r"\{\{te\|([^}|]+)", resto)
        tipo_es = TIPOS_WIKIDEX.get(plano(t.group(1)), "Incolora") if t else "Entrenador"
        if nombre:
            out.append((num, nombre, tipo_es))
    return out


def pokellector(pagina_set, code):
    """Imágenes de una expansión en pokellector.com: {número: (pequeña, grande)}. El número es el del archivo
    («Pikachu.M26.1.62658.thumb.png» es la carta 1, aunque el nombre del archivo no siempre sea el de la carta)."""
    texto = pagina(f"https://www.pokellector.com/{pagina_set}/") or ""
    out = {}
    for url, num in re.findall(r"(https://den-cards\.pokellector\.com/\d+/[^\"' ]+?\." + re.escape(code)
                               + r"\.(\d+)\.\d+\.thumb\.png)", texto):
        out.setdefault(num, (url, url.replace(".thumb.png", ".png")))
    return out


def mcdonalds(hoy, nombres_nuestros, serie_actual):
    """Colecciones de McDonald's que TCGdex aún no tiene: lista en español de WikiDex e imagen oficial (en inglés) de
    pokellector.com. Solo entran si tienen la imagen de todas sus cartas. Devuelve (fichas, esperan)."""
    fichas, esperan = [], []
    nuestros = {plano(n) for n in nombres_nuestros}
    anio = int(hoy[:4])
    for y in (anio - 1, anio, anio + 1):
        nombre = f"Colección de McDonald's {y}"
        if plano(nombre) in nuestros:
            continue   # TCGdex ya la tiene
        lista = wikidex_lista(f"{nombre} (TCG)")
        if not lista:
            continue   # aún no hay página o no tiene la lista
        sid = f"{y}{serie_actual}"
        imgs = pokellector(f"McDonalds-Collection-{y}-Expansion", f"M{str(y)[2:]}")
        hay = {n: imgs[n] for n, _, _ in lista if n in imgs and existe(imgs[n][1])}
        if len(hay) < len(lista):
            esperan.append({"id": sid, "name": nombre, "cartas": len(lista), "con_imagen": len(hay),
                            "motivo": "esperando la imagen oficial de todas sus cartas", "fuente": "WikiDex"})
            continue
        cards = [{"id": f"{sid}-{n}", "num": n, "name": nom, "rarity": "—", "type": t, "set": sid,
                  "img": hay[n][0], "imgHi": hay[n][1], "alts": None, "price": None, "p1": None, "p7": None,
                  "p30": None, "cm": None, "artist": None} for n, nom, t in lista if t != "Energía"]
        fichas.append({"id": sid, "name": nombre, "serie": "mc", "logo": None, "official": len(lista), "lang": "es",
                       "cards": cards, "fuente": "wikidex+pokellector", "fecha": f"{y}-01-01",
                       # Las imágenes son las inglesas: los demás idiomas, «Próximamente».
                       "pendientes": [l for l in IDIOMAS if l != "en"]})
    return fichas, esperan
