#!/usr/bin/env python3
"""Recoge cada día de TCGdex todas las cartas de todas las expansiones publicadas en España y en Japón, con el
precio general de Cardmarket, y publica tres cosas en la carpeta de datos (por defecto ./data, en GitHub la rama `data`):

- sets/<expansión>.json      ficha completa de la expansión (cartas, nombres, rarezas, imágenes, precios de hoy),
                             en el mismo formato que usan la app y la web: así abren un álbum con un solo archivo.
- history/<expansión>.json   historial de precios:
    {"set": "30th", "updated": "...", "dates": ["2026-10-21", ...],
     "cards": {"30th-001": [0.05, ...]},                  # tendencia de Cardmarket de cada día (null si no había)
     "latest": {"30th-001": [0.06, 0.05, 0.06, 0.08]}}    # hoy: tendencia, media 1 día, 7 días, 30 días
- index/cards.json           índice de búsqueda:
    {"updated": "...", "sets": {"30th": ["Celebración 30.º Aniversario", "me", "es"]},
     "cards": [["30th-001", "30th", "001", "Exeggcute", "Común", 0.05, 1], ...]}
                # id, expansión, número, nombre, rareza, precio de hoy,
                # imagen: 1 si TCGdex la tiene, la URL si se ha encontrado en otro sitio (ver imagenes.py; con "~"
                # delante si es provisional), 0 si no hay
                # y, solo en las japonesas, un 8.º campo: el nombre en español del Pokémon (para buscarlas)

Las expansiones japonesas (las que TCGdex tiene en japonés) llevan "ja-" delante del id de TCGdex, también sus
cartas ("ja-M6", "ja-M6-001"): así no chocan con las de aquí (TCGdex usa "neo1" en los dos idiomas, y "SM9"/"sm9"
serían el mismo archivo en un disco que no distingue mayúsculas). En el índice su idioma es "ja". Para poder buscarlas
sin saber japonés, cada carta de Pokémon lleva el nombre en español de su especie (de index/pokedex.json, que se
rellena con las cartas en español: número de la Pokédex -> nombre).

Si una expansión falla (no se puede descargar tras varios intentos, o llega sin los precios que tenía ayer),
esa expansión se queda con los datos del día anterior y el resto se publica. Si fallan demasiadas a la vez
(TCGdex caído), no escribe nada y termina con error.

Las expansiones que fallan se vuelven a intentar al final, tras una espera larga (a veces TCGdex tarda en volver a
tener los precios de una expansión). Con --repaso solo se recogen las expansiones que hoy aún no se han actualizado
(la segunda pasada de la tarde); las demás se quedan como están.

Uso:  python3 scripts/recoger_precios.py [carpeta de datos] [--repaso]
"""
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import cardmarket
import fuentes
import imagenes

API = "https://api.tcgdex.net/v2"
MANUALES = "https://raw.githubusercontent.com/SergiosDiaz/tradeo-precios/main/manuales"
OFICIAL = "https://assets.pokemon.com/static-assets/content-assets/cms2-es-es/img/cards/web"
UA = {"User-Agent": "tradeo-precios (https://github.com/SergiosDiaz/tradeo-precios)"}
ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
REPASO = "--repaso" in sys.argv
# Solo estas expansiones (prueba rápida); las demás se quedan como están.
SOLO = {s for s in os.environ.get("SOLO", "").replace(" ", "").split(",") if s}
DATA = ARGS[0] if ARGS else os.path.join(os.path.dirname(__file__), "..", "data")
WORKERS = 8      # pocas peticiones a la vez: TCGdex es un servicio gratuito y comunitario
SET_VERSION = 6  # versión del formato de sets/<expansión>.json (la misma que espera la app)
MAX_FALLOS = 0.2 # si falla más de esta parte de las expansiones, TCGdex debe de estar caído: no se publica nada
ESPERA_FINAL = 60 if os.environ.get("SOLO") else 900  # segundos antes de reintentar al final las expansiones que han fallado
JAPON = "ja-"    # delante de los ids de las expansiones y cartas japonesas
IDIOMAS_NOMBRES = ("en", "fr", "de", "it", "pt")   # los de TCGdex, además del español, para index/nombres.json
# Las que no se añaden cuando una carta solo está en inglés: no se coleccionan y llenarían los álbumes.
ENERGIAS_BASICAS = {f"{t} Energy" for t in ("Grass", "Fire", "Water", "Lightning", "Psychic", "Fighting", "Darkness", "Metal", "Fairy")}

RAREZAS = {
    "Common": "Común", "Uncommon": "Infrecuente", "Rare": "Rara", "Rare Holo": "Rara Holo",
    "Double rare": "Rara Doble", "Ultra Rare": "Ultra Rara", "Illustration rare": "Rara Ilustración",
    "Special illustration rare": "Rara Ilustración Especial", "Hyper rare": "Rara Híper",
    "Secret Rare": "Rara Secreta", "Pikachu Rare": "Rara Pikachu", "RGB Rare": "Rara RGB",
    "Futuristic Rare": "Rara Futurista", "None": "—", "Ninguno": "—",
    # Las que solo hay en Japón.
    "Art Rare": "Rara Ilustración", "Special Art Rare": "Rara Ilustración Especial", "Super Rare": "Súper Rara",
    "Character Rare": "Rara Personaje", "Character Super Rare": "Súper Rara Personaje", "Shiny Rare": "Rara Variocolor",
    "Shiny Super Rare": "Súper Rara Variocolor", "Shiny Ultra Rare": "Ultra Rara Variocolor", "Mega Hyper Rare": "Rara Híper Mega",
    "Black White Rare": "Rara Blanco y Negro", "Ace Spec Rare": "AS TÁCTICO", "Amazing Rare": "Rara Asombrosa",
    "Crown": "Corona", "Rare Holo LV.X": "Rara Holo LV.X", "Rare PRIME": "Rara PRIME", "LEGEND": "LEYENDA",
}

# Rareza de las japonesas en Limitless (en inglés, a su manera) -> la de aquí. La app la enseña con su símbolo.
RAREZAS_JA = {
    "Common": "Común", "Uncommon": "Infrecuente", "Rare": "Rara", "Holo Rare": "Rara Holo", "Double Rare": "Rara Doble",
    "Triple Rare": "Rara Triple", "Art Rare": "Rara Ilustración", "Special Art Rare": "Rara Ilustración Especial",
    "Secret Rare": "Súper Rara", "Ultra Rare": "Rara Híper", "Mega Ultra Rare": "Mega Hiper Rara",
    "Shiny Rare": "Rara Variocolor", "Shiny Ultra Rare": "Súper Rara Variocolor", "Character Holo Rare": "Rara Personaje",
    "Character Super Rare": "Súper Rara Personaje", "Radiant Rare": "Rara Radiante", "Amazing Rare": "Increíbles",
    "ACE SPEC Rare": "Rara AS TÁCTICO", "Black White Rare": "Rara Blanca y Negra",
}

# Número de la Pokédex -> nombre en español (lo más corto visto: "Pikachu" antes que "Pikachu ex").
POKEDEX = {}
# Código de TCGdex -> nombre de aquí de las expansiones japonesas (se rellena al empezar).
NOMBRES_JA = {}
# Catálogo y guía de precios de Cardmarket (se cargan al empezar), para corregir los productos repetidos.
CARDMARKET = None
# Expansión -> cartas cuyo producto de Cardmarket ha cambiado desde ayer: su historial era el de otra carta.
PRODUCTO_NUEVO = {}
# Expansión de TCGdex -> su código en Limitless (el oficial: «DLR»), para las imágenes y las cartas que le faltan.
CODIGOS = {}
# Una expansión se considera reciente (se le buscan cartas que falten y se mira qué idiomas tienen imagen) durante:
DIAS_RECIENTE = 365
DIAS_IDIOMAS = 90
# Nombre con un tipo en inglés suelto en otro idioma: TCGdex compone así algunas energías («Energía Water Burbujeante»).
MEZCLA = re.compile(r"\b(Grass|Fire|Water|Lightning|Psychic|Fighting|Darkness|Metal|Fairy|Dragon|Colorless)\b")
# Expansiones que no se publican porque solo tienen energías (las de hoy y las de la última publicación).
EXCLUIDAS = set()
# Todo lo que pasa en la ejecución, para el informe del día (data/informe.json, que manda por correo informe.py).
INFORME = {"huecos": {}, "nombres_es": {}, "por_orden": {}, "pendientes": {}, "retenidas": {}, "esperan": [],
           "nuevas_fuera": [], "expansiones_nuevas": [], "fallos": {}}

# Nombre occidental de las expansiones japonesas. Las modernas salen de Limitless (lista de expansiones japonesas
# con su nombre en inglés y el mismo código que TCGdex); las antiguas y las de promos, de esta tabla.
LIMITLESS_JP = "https://limitlesstcg.com/cards/jp"
NOMBRES_JA_FIJOS = {
    "PMCG1": "Expansion Pack", "PMCG2": "Pokémon Jungle", "PMCG3": "Mystery of the Fossils", "PMCG4": "Rocket Gang",
    "PMCG5": "Leaders' Stadium", "PMCG6": "Challenge from the Darkness",
    "neo1": "Gold, Silver, to a New World...", "neo2": "Crossing the Ruins...", "neo3": "Awakening Legends",
    "neo4": "Darkness, and to Light...", "VS1": "Pokémon Card ★VS", "web1": "Pokémon Card ★web",
    "E1": "Base Expansion Pack", "E2": "The Town on No Map", "E3": "Wind from the Sea", "E4": "Split Earth",
    "E5": "Mysterious Mountains",
    "PCG1": "Flight of Legends", "PCG2": "Clash of the Blue Sky", "PCG3": "Rocket Gang Strikes Back",
    "PCG4": "Golden Sky, Silvery Ocean", "PCG5": "Mirage Forest", "PCG6": "Holon Research Tower", "PCG7": "Holon Phantom",
    "PCG8": "Miracle Crystal", "PCG9": "Offense and Defense of the Furthest Ends",
    "SV-P": "Scarlet & Violet Promos", "M-P": "MEGA Promos",
}
# Series japonesas con su nombre de aquí.
SERIES_JA = {
    "PMCG": "Pokémon Card Game (original)", "neo": "Neo", "VS": "VS", "web": "web", "e": "e-Card", "ADV": "ADV",
    "PCG": "PCG", "L": "LEGEND", "XY": "XY", "XYb": "XY BREAK", "SM": "Sol y Luna", "S": "Espada y Escudo",
    "M": "Megaevolución", "SV": "Escarlata y Púrpura",
}


def nombres_japonesas(anteriores):
    """{código de TCGdex: nombre en inglés} de las expansiones japonesas. Si Limitless no responde, los de ayer."""
    nombres = dict(anteriores)
    try:
        req = urllib.request.Request(LIMITLESS_JP, headers={**UA, "User-Agent": "Mozilla/5.0 (tradeo-precios)"})
        with urllib.request.urlopen(req, timeout=60) as r:
            pagina = r.read().decode("utf-8", "ignore")
        for code, dentro in re.findall(r'href="/cards/jp/([A-Za-z0-9\-]+)"[^>]*>(.*?)</a>', pagina, re.S):
            texto = html.unescape(" ".join(re.sub(r"<[^>]+>", " ", dentro).split()))
            if texto.endswith(" " + code):   # «Storm Emeralda M6»: el nombre y el código
                nombres[code] = texto[: -len(code) - 1].strip()
    except Exception as e:
        print(f"::warning title=nombres::no se pudo leer Limitless ({e}); se usan los nombres de ayer")
    nombres.update(NOMBRES_JA_FIJOS)
    return nombres


def es_japonesa(set_id):
    return set_id.startswith(JAPON)


def anotar_pokedex(d):
    """Con una carta en español, apunta el nombre de su Pokémon (solo si es de una sola especie)."""
    dex = d.get("dexId") or []
    nombre = (d.get("name") or "").strip()
    if len(dex) == 1 and nombre:
        k = str(dex[0])
        if k not in POKEDEX or len(nombre) < len(POKEDEX[k]):
            POKEDEX[k] = nombre


def alias_espanol(d):
    """Nombre en español para buscar una carta japonesa: su Pokémon («Pikachu») y lo que lleve en letras latinas
    («ex», «V», «VMAX»…), con «Mega» si es una megaevolución. Vacío si no es un Pokémon conocido."""
    nombres = [POKEDEX[str(n)] for n in d.get("dexId") or [] if str(n) in POKEDEX]
    if not nombres:
        return ""
    nombre = d.get("name") or ""
    extra = [w for w in re.findall(r"[A-Za-z][A-Za-z.]*", nombre) if w.lower() not in {n.lower() for n in nombres}]
    return " ".join((["Mega"] if nombre.startswith("メガ") else []) + nombres + extra)
TIPOS = {
    "Grass": "Planta", "Fire": "Fuego", "Water": "Agua", "Lightning": "Rayo", "Psychic": "Psíquica",
    "Fighting": "Lucha", "Darkness": "Oscura", "Metal": "Metálica", "Dragon": "Dragón",
    "Colorless": "Incolora", "Fairy": "Hada", "Psíquico": "Psíquica",
}


class Fallo(Exception):
    pass


def get(url, retries=3):
    """JSON de una URL. Devuelve None si no existe (404); lanza Fallo si no se puede descargar."""
    for intento in range(retries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            error = f"HTTP {e.code}"
        except Exception as e:  # red, timeout, JSON roto…
            error = str(e)
        if intento < retries:
            time.sleep(3 * (intento + 1))
    raise Fallo(f"{url}: {error}")


def mercado(card):
    markets = [(card.get("pricing") or {}).get("cardmarket")]
    markets += [(v.get("pricing") or {}).get("cardmarket") for v in card.get("variants_detailed") or []]

    def pick(*keys):
        for cm in markets:
            for k in keys:
                if cm and cm.get(k):
                    return round(cm[k], 2)
        return None

    ids = [m.get("idProduct") for m in markets if m] + [(v.get("thirdParty") or {}).get("cardmarket")
                                                         for v in card.get("variants_detailed") or []]
    return [pick("trend", "avg30", "avg"), pick("avg1"), pick("avg7"), pick("avg30")], next((i for i in ids if i), None)


def imagen_oficial(set_id, local):
    """pokemon.com: me02 -> ME02/ME02_ES_125.png, sv03.5 -> SV3PT5/SV3PT5_ES_199.png"""
    if not local.isdigit():
        return None
    code = set_id.upper()
    if "." in code:
        m = re.fullmatch(r"([A-Z]+)0*(\d+)\.(\d+)", code)
        if m:
            code = f"{m.group(1)}{m.group(2)}PT{m.group(3)}"
    return f"{OFICIAL}/{code}/{code}_ES_{int(local)}.png"


def carta(d, set_id, serie, lang):
    """Carta en el formato de la app y la web."""
    local = d.get("localId", "")
    japonesa = es_japonesa(set_id)
    types = d.get("types") or []
    cat = d.get("category") or ""
    nombre = d.get("name") or ""
    # Primero las energías (las especiales también traen tipo: «Energía Agua Burbujeante» es de agua). Sin categoría
    # (cartas de las que solo hay el resumen), por el nombre: «Energía …», «… Energy», «基本水エネルギー».
    if re.search("energ", cat, re.I) or (not cat and re.search(r"^Energía\b|\bEnergy$|エネルギー$", nombre)):
        tipo = "Energía"
    elif types:
        tipo = TIPOS.get(types[0], types[0])
    elif re.search("entren|trainer", cat, re.I):
        tipo = "Entrenador"
    else:
        tipo = "Incolora"
    # Japonesas: solo la imagen de TCGdex (si no la tiene, la busca imagenes.py).
    base = d.get("image") or (f"https://assets.tcgdex.net/en/{serie}/{set_id}/{local}" if serie and not japonesa else None)
    official = imagen_oficial(set_id, local) if lang == "es" else None
    alts = [a for a in [official if base else None,
                        base.replace("/es/", "/en/") + "/low.webp" if base and "/es/" in base else None] if a]
    precios, cm = mercado(d)
    rareza = d.get("rarity")
    ficha = {
        "id": (JAPON if japonesa else "") + d["id"], "num": local, "name": d.get("name", ""),
        "rarity": RAREZAS.get(rareza, rareza) if rareza else "—", "type": tipo, "set": set_id,
        "img": base + "/low.webp" if base else official, "imgHi": base + "/high.webp" if base else official,
        "alts": alts or None, "price": precios[0], "p1": precios[1], "p7": precios[2], "p30": precios[3],
        "cm": cm, "artist": d.get("illustrator"),
    }
    if japonesa:
        alias = alias_espanol(d)
        if alias:
            ficha["alias"] = alias
    elif lang == "es":
        anotar_pokedex(d)
    return ficha, precios


def orden(c):
    n = c["num"]
    if n.isdigit():
        return (0, int(n), "")
    digits = re.sub(r"\D", "", n)
    return (1, int(digits) if digits else 0, n)


def expansion(set_id, serie):
    """Ficha completa de una expansión (en español; si TCGdex no la tiene en español, en inglés).
    Las japonesas ("ja-…"), en japonés."""
    japonesa = es_japonesa(set_id)
    tcg_id = set_id[len(JAPON):] if japonesa else set_id
    for lang in (("ja",) if japonesa else ("es", "en")):
        info = get(f"{API}/{lang}/sets/{urllib.parse.quote(tcg_id)}")
        if info and info.get("cards"):
            break
    else:
        return None
    briefs = info["cards"]

    # TCGdex tiene menos cartas en español que en inglés (sobre todo promos): las que faltan se añaden en inglés.
    # Además se guarda el nombre inglés de cada carta, para reconocer con la cámara las impresas en inglés.
    otros = {}
    if not japonesa:
        def lista(idioma):
            try:
                return idioma, (get(f"{API}/{idioma}/sets/{urllib.parse.quote(tcg_id)}") or {}).get("cards") or []
            except Fallo as e:   # la expansión sigue valiendo: esos nombres se quedan como ayer
                print(f"::warning title={set_id}::sin nombres en {idioma}: {e}")
                return idioma, []
        with ThreadPoolExecutor(WORKERS) as ex:
            otros = dict(ex.map(lista, [i for i in IDIOMAS_NOMBRES if i != lang]))
    nombres_en, solo_en = {}, []
    if lang == "es":
        en = otros.get("en", [])
        nombres_en = {b["id"]: b.get("name") or "" for b in en}
        conocidas = {b["id"] for b in briefs}
        solo_en = [b for b in en if b["id"] not in conocidas and b.get("name") not in ENERGIAS_BASICAS]

    def ficha(b, idioma=lang):
        return b, get(f"{API}/{idioma}/cards/{urllib.parse.quote(b['id'])}"), idioma

    with ThreadPoolExecutor(WORKERS) as ex:
        fichas = list(ex.map(ficha, briefs))   # si una carta falla, Fallo se propaga y se aborta todo
        fichas += list(ex.map(lambda b: ficha(b, "en"), solo_en))
    if briefs and not japonesa and not any(mercado(d or b)[0][0] is not None for b, d, _ in fichas):
        diagnostico(briefs[0]["id"])
    cards, latest, index = [], {}, []
    for brief, d, idioma in fichas:
        c, p = carta(d or brief, set_id, serie, idioma)
        cards.append(c)
        if p[0] is not None:
            latest[c["id"]] = p
        fila = [c["id"], set_id, c["num"], c["name"], c["rarity"], p[0], 1 if brief.get("image") else 0]
        nombre_en = nombres_en.get(brief["id"])
        if c.get("alias"):
            fila.append(c["alias"])
        elif nombre_en and nombre_en != c["name"]:
            fila += [None, nombre_en]   # el 7 es el nombre en español de las japonesas
        index.append(fila)
    # Código en Limitless (el oficial de la expansión): cartas que TCGdex no tiene, nombres en español de las que
    # solo tiene en inglés, e imágenes (ver imagenes.py).
    code = None if japonesa else (info.get("abbreviation") or {}).get("official")
    salida = (info.get("releaseDate") or "")[:10]
    hoy = dt.date.today()
    reciente = bool(salida) and (hoy - dt.date.fromisoformat(salida)).days <= DIAS_RECIENTE
    huecos = []
    # Japonesas: la rareza de Limitless, carta a carta (TCGdex las mezcla: su «Rara Secreta» es SR en unas y UR en
    # otras). Limitless llama «Secret Rare» a la SR (arte completo) y «Ultra Rare» a la UR/MUR (dorada).
    if japonesa:
        try:
            lim_ja = fuentes.cartas(tcg_id, "jp")
        except Exception:
            lim_ja = {}
        cambiadas = 0
        for c in cards:
            r = RAREZAS_JA.get((lim_ja.get(c["num"].lstrip("0") or "0") or {}).get("rareza", ""))
            if r and r != c["rarity"]:
                c["rarity"] = r
                cambiadas += 1
                for fila in index:
                    if fila[0] == c["id"]:
                        fila[4] = r
        if cambiadas:
            print(f"{set_id}: {cambiadas} rarezas de Limitless")
    if code and set_id not in imagenes.LIMITLESS_SETS and reciente:
        # Solo si Limitless tiene más o menos las mismas cartas: hay códigos compartidos (30th y 30th-c son «30C» en
        # TCGdex, y en Limitless «30C» es la grande), y con el de otra expansión saldrían cartas e imágenes de otra.
        try:
            n_lim = len(fuentes.cartas(code, "es"))
        except Exception:
            n_lim = 0
        if not (len(cards) * 0.9 <= n_lim <= len(cards) * 1.15 + 3) or code in CODIGOS.values():
            if n_lim:
                print(f"{set_id}: Limitless «{code}» tiene {n_lim} cartas y aquí hay {len(cards)}: no se usa")
            code = None
    elif code:
        code = imagenes.LIMITLESS_SETS.get(set_id, code)
    if code and (reciente or set_id in imagenes.LIMITLESS_SETS):
        CODIGOS[set_id] = code
        try:
            huecos = fuentes.huecos(set_id, code, cards, lambda r: RAREZAS.get(r, r),
                                    lambda t: TIPOS.get(t) or {"Trainer": "Entrenador", "Energy": "Energía"}.get(t, "Incolora"))
            if lang == "es":
                es_lim = fuentes.nombres_es(code)
                cambiados = []
                for c, (_, _, idioma) in zip(cards, fichas):
                    n = es_lim.get(c["num"].lstrip("0") or "0")
                    if n and n != c["name"] and (idioma == "en" or MEZCLA.search(c["name"])):
                        nombres_en.setdefault(c["id"], c["name"])
                        cambiados.append(f'{c["num"]} {c["name"]} → {n}')
                        c["name"] = n
                if cambiados:
                    INFORME["nombres_es"][set_id] = cambiados
        except Exception as e:   # Limitless caído: hoy sin huecos
            print(f"::warning title={set_id}::Limitless: {e}")
    if len(huecos) > max(10, len(cards) * 0.1):
        print(f"::warning title={set_id}::Limitless tiene {len(huecos)} cartas que aquí no: demasiadas, no se añaden")
        INFORME["huecos"][set_id] = [f"NO añadidas: {len(huecos)} cartas de Limitless (demasiadas, revisar)"]
        huecos = []
    for c, en in huecos:
        cards.append(c)
        nombres_en[c["id"]] = en
        index.append([c["id"], set_id, c["num"], c["name"], c["rarity"], None, 0]
                     + ([None, en] if en != c["name"] else []))
    if huecos:
        INFORME["huecos"][set_id] = [f'{c["num"]} {c["name"]}' for c, _ in huecos]
    # Nombre en español de las que solo estaban en inglés (Limitless): en el índice también.
    for fila in index:
        c = next((x for x in cards if x["id"] == fila[0]), None)
        if c and fila[3] != c["name"]:
            fila[3] = c["name"]
            if len(fila) == 7:
                fila += [None, nombres_en.get(c["id"])]
    # Idiomas que aún no tienen imágenes (en la app salen como «Próximamente»): solo en las expansiones recientes.
    pendientes = []
    if not japonesa and salida and (hoy - dt.date.fromisoformat(salida)).days <= DIAS_IDIOMAS and briefs:
        listas = {lang: briefs, **otros}
        primera = sorted(cards, key=orden)[0]["num"]
        lim = fuentes.idiomas_con_imagen(code, primera) if code else []
        codigo_pc = fuentes.codigo_oficial(set_id)
        for l in fuentes.IDIOMAS:
            con = sum(1 for b in listas.get(l, []) if b.get("image"))
            if con < len(briefs) * 0.95 and l not in lim:
                # La oficial de pokemon.com también cuenta (baja resolución, pero es la suya)
                o = fuentes.oficial(codigo_pc, primera, l)
                if not (o and fuentes.existe(o)):
                    pendientes.append(l)
        if pendientes:
            INFORME["pendientes"][set_id] = pendientes
    filas = {fila[0]: fila for fila in index}

    def precio(cid, p):
        filas[cid][5] = p[0]
        if p[0] is not None:
            latest[cid] = p
        else:
            latest.pop(cid, None)
    # Cartas con el producto de Cardmarket de otra versión (Growlithe 106 con el de la 018): el bueno y su precio.
    for cid, p in cardmarket.corregir(set_id, cards, CARDMARKET).items():
        precio(cid, p)
    # Las que TCGdex deja sin producto de Cardmarket (aunque esté), por su nombre en inglés.
    if not japonesa:
        ingles = {c["id"]: nombres_en.get(c["id"]) or (c["name"] if idioma == "en" else None)
                  for c, (_, _, idioma) in zip(cards, fichas)}
        ingles.update({c["id"]: en for c, en in huecos})
        for cid, p in cardmarket.enlazar(set_id, cards, CARDMARKET, ingles).items():
            precio(cid, p)
        for cid, p in cardmarket.enlazar_huecos(set_id, cards, {c["id"] for c, _ in huecos}, CARDMARKET, ingles).items():
            precio(cid, p)
        # Lo que sigue sin producto o con el de otra carta, por el orden de Cardmarket (si cuadra entero).
        orden_ok = cardmarket.por_orden(set_id, cards, CARDMARKET)
        for cid, p in orden_ok.items():
            precio(cid, p)
        if orden_ok:
            INFORME["por_orden"][set_id] = sorted(cid.rsplit("-", 1)[-1] for cid in orden_ok)
    try:
        ayer = {c["id"]: c for c in json.load(open(os.path.join(DATA, "sets", f"{set_id}.json")))["cards"]}
    except (OSError, ValueError, KeyError):
        ayer = {}
    if CARDMARKET is None:
        # Sin el catálogo de Cardmarket no se puede corregir: las cartas que ayer se corrigieron (TCGdex les sigue dando
        # el producto de otra versión, compartido) se quedan con su producto y su precio de ayer, no con los de la otra.
        repetidos = Counter(c["cm"] for c in cards if c.get("cm"))
        for c in cards:
            a = ayer.get(c["id"])
            # (y las que hoy llegan sin producto: las que enlazó el robot, o TCGdex a medio actualizar)
            if a and a.get("cm") and c.get("cm") != a["cm"] and (not c.get("cm") or repetidos[c["cm"]] > 1):
                c["cm"] = a["cm"]
                c["price"], c["p1"], c["p7"], c["p30"] = (a.get(k) for k in ("price", "p1", "p7", "p30"))
                precio(c["id"], [c["price"], c["p1"], c["p7"], c["p30"]])
    # Y el precio de todas, directamente de la guía de Cardmarket (la de TCGdex es la misma, pero con retraso).
    for cid, p in cardmarket.poner_precios(cards, CARDMARKET, ayer).items():
        precio(cid, p)
    PRODUCTO_NUEVO[set_id] = {c["id"] for c in cards
                              if ayer.get(c["id"], {}).get("cm") and c.get("cm") and ayer[c["id"]]["cm"] != c["cm"]}
    # El nombre de cada carta en otros idiomas, solo si es distinto (Aroa: Lacey, Taro, Tara, Rupi, Tarsila).
    base = {c["id"]: c["name"] for c in cards}
    nombres = {}
    for idioma, lista_idioma in otros.items():
        for b in lista_idioma:
            n = b.get("name")
            # TCGdex deja el tipo en inglés en algunas energías («Énergie Water Pétillante»): el de Limitless.
            if n and code and idioma != "en" and MEZCLA.search(n):
                try:
                    n = fuentes.cartas(code, idioma).get(b["id"].rsplit("-", 1)[-1].lstrip("0") or "0", {}).get("name") or n
                except Exception:
                    pass
            if n and b["id"] in base and n != base[b["id"]]:
                nombres.setdefault(b["id"], {})[idioma] = n
    cards.sort(key=orden)
    nombre = info.get("name", set_id)
    if japonesa and NOMBRES_JA.get(tcg_id):
        nombre = NOMBRES_JA[tcg_id]   # el de aquí; el japonés se queda en nameJa
    ficha_set = {
        "id": set_id, "name": nombre, "serie": serie, "logo": info.get("logo"),
        "official": (info.get("cardCount") or {}).get("official", 0), "lang": lang, "cards": cards,
        "at": time.time(), "v": SET_VERSION,
    }
    if pendientes:
        ficha_set["pendientes"] = pendientes   # idiomas que la app enseña como «Próximamente»
    if japonesa:
        ficha_set["nameJa"] = info.get("name", set_id)
    return ficha_set, latest, index, lang, nombres


def diagnostico(card_id):
    """Qué responde TCGdex para una carta que llega sin precio (para entender los fallos en GitHub)."""
    for lang in ("es", "en"):
        url = f"{API}/{lang}/cards/{urllib.parse.quote(card_id)}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                d = json.load(r)
                cabeceras = {k: v for k, v in r.headers.items() if k.lower() in ("server", "via", "x-served-by", "cf-ray", "age", "date")}
            print(f"  diagnóstico {lang} {card_id}: HTTP 200, claves={sorted(d.keys())[:12]}, "
                  f"pricing={json.dumps(d.get('pricing'))[:200]}, cabeceras={cabeceras}")
        except urllib.error.HTTPError as e:
            print(f"  diagnóstico {lang} {card_id}: HTTP {e.code}")
        except Exception as e:
            print(f"  diagnóstico {lang} {card_id}: {e}")


def precios_de_ayer(set_id):
    """Cuántas cartas de la expansión tenían precio en la última publicación."""
    path = os.path.join(DATA, "history", f"{set_id}.json")
    try:
        return len(json.load(open(path)).get("latest") or {})
    except (OSError, ValueError):
        return 0


def actualizada_hoy(set_id, hoy):
    """Si el historial de la expansión ya tiene el día de hoy (para el repaso de la tarde)."""
    try:
        return hoy in json.load(open(os.path.join(DATA, "history", f"{set_id}.json"))).get("dates", [])
    except (OSError, ValueError):
        return False


def historial(set_id, hoy, latest):
    path = os.path.join(DATA, "history", f"{set_id}.json")
    data = json.load(open(path)) if os.path.exists(path) else {"set": set_id, "dates": [], "cards": {}}
    dates, cards = data["dates"], data["cards"]
    if hoy in dates:
        col = dates.index(hoy)
    else:
        dates.append(hoy)
        col = len(dates) - 1
        for serie in cards.values():
            serie.append(None)
    for cid, p in latest.items():
        serie = cards.setdefault(cid, [None] * len(dates))
        serie.extend([None] * (len(dates) - len(serie)))
        if cid in PRODUCTO_NUEVO.get(set_id, ()):
            serie[:] = [None] * len(dates)   # lo de antes era el precio de otra carta
        serie[col] = p[0]
    data["latest"] = latest
    data["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return data


def escribir(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    os.replace(tmp, path)


def indice_anterior():
    """Expansiones y filas del índice publicado la última vez, por expansión."""
    try:
        j = json.load(open(os.path.join(DATA, "index", "cards.json")))
    except (OSError, ValueError):
        return {}, {}
    filas = {}
    for c in j.get("cards", []):
        filas.setdefault(c[1], []).append(c)
    return j.get("sets", {}), filas


def main():
    hoy = dt.date.today().isoformat()
    inicio = time.time()
    series = [s["id"] for s in get(f"{API}/es/series") if s["id"] != "tcgp"]   # TCG Pocket es digital
    expansiones = [(x["id"], sid) for sid in series for x in (get(f"{API}/es/series/{sid}") or {}).get("sets", [])]
    # Las japonesas, después: así ya se conoce el nombre en español de cada Pokémon.
    series_ja = [s["id"] for s in get(f"{API}/ja/series") or []]
    expansiones += [(JAPON + x["id"], sid) for sid in series_ja
                    for x in (get(f"{API}/ja/series/{urllib.parse.quote(sid)}") or {}).get("sets", [])]
    # Cada expansión una vez: TCGdex lista dos veces alguna (ラセンフォース, BW8a), y sus cartas salían repetidas en el índice.
    vistas = set()
    expansiones = [e for e in expansiones if not (e[0] in vistas or vistas.add(e[0]))]
    sets_ayer, filas_ayer = indice_anterior()
    try:
        EXCLUIDAS.update(json.load(open(os.path.join(DATA, "index", "sets.json"))).get("excluidas", []))
    except (OSError, ValueError):
        pass
    nombres_path = os.path.join(DATA, "index", "nombres_ja.json")
    try:
        anteriores = json.load(open(nombres_path)).get("sets", {})
    except (OSError, ValueError):
        anteriores = {}
    NOMBRES_JA.update(nombres_japonesas(anteriores))
    global CARDMARKET
    CARDMARKET = cardmarket.cargar()
    pokedex_path = os.path.join(DATA, "index", "pokedex.json")
    try:
        POKEDEX.update(json.load(open(pokedex_path)))
    except (OSError, ValueError):
        pass

    # Primero se descarga todo en memoria y después se escribe.
    resultados, fallos, al_dia = {}, {}, set()

    def recoger(set_id, serie, esperas):
        """Descarga una expansión. TCGdex a veces la devuelve a medio actualizar, sin precios: si ayer tenía
        precios y hoy faltan más de la mitad, se reintenta tras cada espera; si sigue igual, es un fallo."""
        try:
            r = expansion(set_id, serie)
            if not r and set_id in sets_ayer:
                raise Fallo("TCGdex no devuelve ninguna carta")
            antes = precios_de_ayer(set_id)
            for espera in esperas:
                if not r or antes < 5 or len(r[1]) >= antes / 2:
                    break
                print(f"… {set_id}: {len(r[1])} precios (ayer {antes}); se reintenta en {espera} s")
                time.sleep(espera)
                r = expansion(set_id, serie)
            if r and antes >= 5 and len(r[1]) < antes / 2:
                raise Fallo(f"solo {len(r[1])} cartas con precio (ayer {antes})")
        except Fallo as e:
            fallos[set_id] = str(e)
            print(f"✗ {set_id}: {e}")
            return
        fallos.pop(set_id, None)
        if not r:
            print(f"{set_id}: sin cartas en TCGdex")
            return
        resultados[set_id] = r
        print(f"{set_id} ({r[3]}): {len(r[1])}/{len(r[0]['cards'])} con precio")

    for set_id, serie in expansiones:
        if (REPASO and actualizada_hoy(set_id, hoy)) or (SOLO and set_id not in SOLO):
            al_dia.add(set_id)
            continue
        recoger(set_id, serie, (60, 180))

    # Las que han fallado se reintentan al final, con más margen.
    if fallos and len(fallos) <= len(expansiones) * MAX_FALLOS:
        pendientes = [(s, serie) for s, serie in expansiones if s in fallos]
        print(f"\n{len(pendientes)} expansiones con fallos: se reintentan en {ESPERA_FINAL} s")
        time.sleep(ESPERA_FINAL)
        for set_id, serie in pendientes:
            recoger(set_id, serie, (120, 300))
    if REPASO:
        print(f"Repaso: {len(al_dia)} expansiones ya estaban al día, {len(expansiones) - len(al_dia)} recogidas de nuevo")

    # Si falla mucho a la vez, lo más probable es que TCGdex esté caído: mejor no tocar nada.
    if len(fallos) > (len(expansiones) - len(al_dia)) * MAX_FALLOS and not (REPASO and len(fallos) <= 3):
        print(f"\n{len(fallos)} de {len(expansiones)} expansiones con errores: no se publica nada hoy.")
        sys.exit(1)

    ids_ayer = {fila[0] for filas_set in filas_ayer.values() for fila in filas_set}

    # Las energías entran con su expansión (son parte de su numeración: Dominio Delta 132-134). Solo se esconden las
    # expansiones que son únicamente energías (sve, mee): van en «excluidas» de index/sets.json.
    for set_id in list(resultados):
        cards_set = resultados[set_id][0]["cards"]
        if cards_set and all(c.get("type") == "Energía" for c in cards_set):
            del resultados[set_id]
            EXCLUIDAS.add(set_id)

    # Japonesas que TCGdex aún no tiene, desde Limitless (Aura Seeker). Con los productos de Cardmarket por orden.
    try:
        conocidas = {s[len(JAPON):] for s, _ in expansiones if es_japonesa(s)}
        alias_ja = {f[3]: f[7] for filas_set in filas_ayer.values() for f in filas_set
                    if f[1].startswith(JAPON) and len(f) > 7 and f[7]}
        series_ja = {s[len(JAPON):]: serie for s, serie in expansiones if es_japonesa(s)}

        def serie_de(code):
            """La serie de sus hermanas: «M7» -> la de M6, M5…; «MG» (sin hermanas MGn) -> la de «M»."""
            letras = re.match(r"[A-Za-z]+", code)
            letras = letras.group(0) if letras else code
            for k in range(len(letras), 0, -1):
                hermanas = [serie for c, serie in series_ja.items() if re.fullmatch(re.escape(letras[:k]) + r"\d+[a-z]?", c)]
                if hermanas:
                    return Counter(hermanas).most_common(1)[0][0]
            return letras

        nuevas, esperan = fuentes.japonesas_nuevas(
            conocidas, ids_ayer, hoy, lambda r: RAREZAS.get(r, r) if r else "—",
            lambda t: TIPOS.get(t) or {"Trainer": "Entrenador", "Energy": "Energía"}.get(t, "Incolora"),
            alias_ja.get, serie_de)
        INFORME["esperan"] += esperan
        # Productos de Cardmarket que ya son de otra expansión (los de la propia expansión, publicada ayer, no cuentan).
        usados_por_set = {}
        for nombre_archivo in os.listdir(os.path.join(DATA, "sets")) if os.path.isdir(os.path.join(DATA, "sets")) else []:
            try:
                usados_por_set[nombre_archivo[:-5]] = {c.get("cm") for c in json.load(open(os.path.join(DATA, "sets", nombre_archivo)))["cards"]}
            except (OSError, ValueError, KeyError):
                pass
        for s_id, r in resultados.items():
            usados_por_set[s_id] = {c.get("cm") for c in r[0]["cards"]}
        for f in nuevas:
            if SOLO and f["id"] not in SOLO:
                continue
            sid = f["id"]
            usados = set().union(*(v for k, v in usados_por_set.items() if k != Lang_archivo(sid)))
            cardmarket.nueva_por_orden(sid, f["cards"], CARDMARKET, usados, f.get("fecha"), lambda c: c.get("alias"))
            latest = {c["id"]: [c["price"], c["p1"], c["p7"], c["p30"]] for c in f["cards"] if c.get("price") is not None}
            fila = lambda c: [c["id"], sid, c["num"], c["name"], c["rarity"], c["price"], c["img"]] + (
                [c["alias"]] if c.get("alias") else [])
            ficha = {k: v for k, v in f.items() if k not in ("fecha", "faltan")}
            ficha.update({"at": time.time(), "v": SET_VERSION})
            resultados[sid] = (ficha, latest, [fila(c) for c in f["cards"]], "ja", {})
            if not any(s == sid for s, _ in expansiones):
                expansiones.append((sid, ficha["serie"]))
            NOMBRES_JA.setdefault(sid[len(JAPON):], f["name"])
            if f["cards"] and f["cards"][0].get("cm") in CARDMARKET.producto if CARDMARKET else False:
                total_cm = len(CARDMARKET.expansion.get(CARDMARKET.producto[f["cards"][0]["cm"]]["idExpansion"], ()))
                if total_cm > len(f["cards"]):
                    INFORME["esperan"].append({"id": sid, "name": f["name"], "fecha": f.get("fecha"),
                                               "cartas": total_cm - len(f["cards"]), "con_imagen": 0,
                                               "motivo": f"Cardmarket ya tiene {total_cm} cartas y aquí hay {len(f['cards'])}: "
                                                         f"las {total_cm - len(f['cards'])} que faltan esperan lista e imagen",
                                               "fuente": "Cardmarket"})
            if f["faltan"]:
                INFORME["esperan"].append({"id": sid, "name": f["name"], "fecha": f.get("fecha"), "cartas": len(f["faltan"]),
                                           "con_imagen": 0, "motivo": "cartas esperando imagen: " + ", ".join(f["faltan"]),
                                           "fuente": "Limitless"})
            print(f"{sid} ({f['name']}): {len(f['cards'])} cartas desde Limitless, "
                  f"{len(latest)} con precio de Cardmarket")
    except Exception as e:
        print(f"::warning title=Limitless::japonesas nuevas: {e}")

    # McDonald's que TCGdex aún no tiene: lista de WikiDex e imagen oficial de pokellector.com (la colección entra
    # cuando tiene la imagen de todas sus cartas). Precio de Cardmarket por el nombre.
    try:
        actual = next((serie for s, serie in reversed(expansiones) if not es_japonesa(s) and re.fullmatch(r"[a-z]+0?\d+", s)), "me")
        # Solo las que tiene TCGdex: las que montó el robot ayer (la propia McDonald's) se vuelven a montar.
        de_tcgdex = {s for s, _ in expansiones if not resultados.get(s, ({},))[0].get("fuente")}
        nombres_nuestros = [sets_ayer[s][0] for s in de_tcgdex if s in sets_ayer] + [
            r[0]["name"] for s, r in resultados.items() if s in de_tcgdex]
        mcd, esperan_mcd = fuentes.mcdonalds(hoy, nombres_nuestros, actual)
        INFORME["esperan"] += esperan_mcd
        usados_mcd = {c.get("cm") for r in resultados.values() for c in r[0]["cards"]}
        for f in mcd:
            sid = f["id"]
            if SOLO and sid not in SOLO:
                continue
            cardmarket.nueva_por_nombre(sid, f["cards"], CARDMARKET, usados_mcd, f"{sid[:4]}-01-01")
            latest = {c["id"]: [c["price"], c["p1"], c["p7"], c["p30"]] for c in f["cards"] if c.get("price") is not None}
            ficha = {k: v for k, v in f.items() if k not in ("fecha",)}
            ficha.update({"at": time.time(), "v": SET_VERSION})
            resultados[sid] = (ficha, latest, [[c["id"], sid, c["num"], c["name"], c["rarity"], c["price"], c["img"]]
                                               for c in f["cards"]], "es", {})
            if not any(s == sid for s, _ in expansiones):
                expansiones.append((sid, "mc"))
            if f["pendientes"]:
                INFORME["pendientes"][sid] = f["pendientes"]
            print(f"{sid} ({f['name']}): {len(f['cards'])} cartas desde WikiDex y Pokellector, {len(latest)} con precio")
    except Exception as e:
        print(f"::warning title=McDonald's::{e}")

    # Expansiones de aquí que TCGdex aún no tiene (Flowing Fists): lista de Limitless (o TCGplayer + WikiDex),
    # imágenes de Limitless o pokemon.com; sale cuando un idioma tiene la imagen de todas sus cartas. Con el id que le
    # pondrá TCGdex («me07»): cuando TCGdex la tenga, sigue igual con sus datos.
    try:
        rarezas = {k.lower(): v for k, v in RAREZAS.items()}
        occ, esperan_occ = fuentes.occidentales_nuevas(
            {s for s, _ in expansiones if not es_japonesa(s)}, set(CODIGOS.values()), hoy,
            lambda r: rarezas.get((r or "").lower(), r or "—"),
            lambda t: TIPOS.get(t) or {"Trainer": "Entrenador", "Energy": "Energía"}.get(t, "Incolora"))
        INFORME["esperan"] += esperan_occ
        usados_occ = {c.get("cm") for r in resultados.values() for c in r[0]["cards"]}
        for f in occ:
            sid = f["id"]
            if SOLO and sid not in SOLO:
                continue
            ingles = f.pop("ingles")
            cambios = cardmarket.nueva_por_orden(sid, f["cards"], CARDMARKET, usados_occ, f.get("fecha"), lambda c: ingles.get(c["id"]))
            if not cambios:
                cardmarket.nueva_por_nombre(sid, f["cards"], CARDMARKET, usados_occ,
                                            (dt.date.fromisoformat(f["fecha"]) - dt.timedelta(days=60)).isoformat())
            latest = {c["id"]: [c["price"], c["p1"], c["p7"], c["p30"]] for c in f["cards"] if c.get("price") is not None}
            ficha = {k: v for k, v in f.items() if k not in ("fecha", "abbr")}
            ficha.update({"at": time.time(), "v": SET_VERSION})
            filas = [[c["id"], sid, c["num"], c["name"], c["rarity"], c["price"], c["img"]]
                     + ([None, ingles[c["id"]]] if ingles.get(c["id"]) and ingles[c["id"]] != c["name"] else [])
                     for c in f["cards"]]
            resultados[sid] = (ficha, latest, filas, f["lang"], {})
            if not any(s == sid for s, _ in expansiones):
                expansiones.append((sid, f["serie"]))
            if f.get("abbr"):
                CODIGOS[sid] = f["abbr"]
            if f["pendientes"]:
                INFORME["pendientes"][sid] = f["pendientes"]
            print(f"{sid} ({f['name']}): {len(f['cards'])} cartas sin TCGdex ({f['fuente']}), {len(latest)} con precio, "
                  f"idiomas pendientes: {', '.join(f['pendientes']) or 'ninguno'}")
    except Exception as e:
        print(f"::warning title=occidentales::{e}")

    # Imagen para las cartas que TCGdex no tiene. Si algo falla aquí, se publica igual (con las de TCGdex).
    imagenes.LIMITLESS_SETS.update(CODIGOS)
    tiene_tcgdex = {fila[0] for r in resultados.values() for fila in r[2] if fila[6] == 1}
    try:
        resueltas, tiene_tcgdex = imagenes.resolver({sid: r[0] for sid, r in resultados.items()}, tiene_tcgdex,
                                                    imagen_oficial, DATA, hoy)
    except Exception as e:
        print(f"::warning title=imágenes::no se pudieron buscar imágenes extra: {e}")
        resueltas = {}
    # Imágenes subidas a mano (manuales/<expansión>/<idioma>/<número>.jpg en la rama main): las fotos o escaneos de
    # cartas que no están en ninguna web (McDonald's 2026 en español). Mandan sobre las demás en su idioma, y ese
    # idioma deja de estar pendiente cuando están todas.
    manuales_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "manuales")
    manual = {}
    for set_id, r in resultados.items():
        ficha_set, _, index, _, _ = r
        for l in fuentes.IDIOMAS:
            carpeta = os.path.join(manuales_dir, set_id, l)
            if not os.path.isdir(carpeta):
                continue
            archivos = {os.path.splitext(a)[0].lstrip("0") or "0": a for a in os.listdir(carpeta)
                        if a.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))}
            puestas = 0
            for c in ficha_set["cards"]:
                a = archivos.get(c["num"].lstrip("0") or "0")
                if not a:
                    continue
                url = f"{MANUALES}/{urllib.parse.quote(set_id)}/{l}/{urllib.parse.quote(a)}"
                if l == ficha_set.get("lang") or not c.get("img"):
                    c["alts"] = [u for u in [c.get("img")] + (c.get("alts") or []) if u and u != url] or None
                    c["img"] = c["imgHi"] = url
                    manual[c["id"]] = url
                puestas += 1
            if puestas == len(ficha_set["cards"]) and l in (ficha_set.get("pendientes") or []):
                ficha_set["pendientes"] = [x for x in ficha_set["pendientes"] if x != l]
                INFORME["pendientes"][set_id] = ficha_set["pendientes"]
            if puestas:
                print(f"{set_id}: {puestas} imágenes manuales en {l}")

    # Las que traen su propia imagen de fuera (japonesas de Limitless, McDonald's de Pokellector) se quedan con ella.
    propias = {c["id"]: c["img"] for r in resultados.values() if r[0].get("fuente") for c in r[0]["cards"] if c.get("img")}
    for r in resultados.values():
        # Las cartas solo en inglés de una expansión en español: quien vea un 1 buscaría su imagen en español, y no está.
        en_ingles = {c["id"]: c["img"] for c in r[0]["cards"] if r[3] == "es" and "/en/" in (c.get("img") or "")}
        for fila in r[2]:
            # En el índice: 1 si TCGdex tiene imagen, la URL si se ha encontrado en otro sitio ("~" delante si es
            # provisional, de otra versión de la carta), 0 si no hay.
            fila[6] = manual.get(fila[0]) or (1 if fila[0] in tiene_tcgdex else resueltas.get(fila[0], 0) or propias.get(fila[0], 0))
            if fila[6] == 1 and fila[0] in en_ingles:
                fila[6] = en_ingles[fila[0]]

    # Ninguna carta nueva entra sin su imagen de verdad: las que no tienen ninguna (o solo la de otra carta) esperan.
    # Si una expansión nueva se queda sin ninguna, no se publica (sale en el informe como esperando imágenes).
    for set_id in list(resultados):
        ficha_set, latest, index, lang, _ = resultados[set_id]
        sin = {f[0] for f in index if f[0] not in ids_ayer
               and (not f[6] or (isinstance(f[6], str) and f[6].startswith("~")))}
        if not sin:
            continue
        INFORME["retenidas"][set_id] = [f"{c['num']} {c['name']}" for c in ficha_set["cards"] if c["id"] in sin]
        ficha_set["cards"] = [c for c in ficha_set["cards"] if c["id"] not in sin]
        index[:] = [f for f in index if f[0] not in sin]
        for cid in sin:
            latest.pop(cid, None)
        if not ficha_set["cards"]:
            del resultados[set_id]
            INFORME["esperan"].append({"id": set_id, "name": ficha_set["name"], "cartas": len(sin), "con_imagen": 0,
                                       "motivo": "esperando imágenes", "fuente": "TCGdex"})

    # Lo que ha ido bien se publica; lo que ha fallado se queda con los datos del día anterior.
    index_sets, index_cards = {}, []
    for set_id, _ in expansiones:
        if set_id in EXCLUIDAS and set_id not in resultados:
            continue   # solo energías
        if set_id in resultados:
            ficha_set, latest, index, lang, _ = resultados[set_id]
            escribir(os.path.join(DATA, "sets", f"{set_id}.json"), ficha_set)
            if latest:
                escribir(os.path.join(DATA, "history", f"{set_id}.json"), historial(set_id, hoy, latest))
            index_sets[set_id] = [ficha_set["name"], ficha_set["serie"], lang]
            index_cards += index
        elif set_id in al_dia and set_id in sets_ayer:
            # Repaso: ya se publicó hoy por la mañana.
            index_sets[set_id] = sets_ayer[set_id]
            index_cards += filas_ayer.get(set_id, [])
        elif set_id in fallos:
            if set_id in sets_ayer:
                index_sets[set_id] = sets_ayer[set_id]
                index_cards += filas_ayer.get(set_id, [])
                aviso = "se quedan los datos del día anterior"
            else:
                aviso = "aún no tenía datos publicados, hoy no se publica"
            print(f"::warning title={set_id}::{fallos[set_id]}: {aviso}")   # aviso visible en GitHub Actions
            INFORME["fallos"][set_id] = f"{fallos[set_id]}: {aviso}"
    # Red de seguridad: ninguna expansión publicada desaparece porque hoy no se haya podido rehacer (TCGdex o la fuente
    # de fuera caída): se queda con los datos de ayer y sale en el informe.
    for set_id in sets_ayer:
        if set_id not in index_sets and set_id not in EXCLUIDAS:
            index_sets[set_id] = sets_ayer[set_id]
            index_cards += filas_ayer.get(set_id, [])
            INFORME["fallos"][set_id] = "hoy no se ha podido rehacer: se quedan los datos de ayer"
            print(f"::warning title={set_id}::hoy no se ha podido rehacer: se quedan los datos de ayer")
    # Las japonesas, con su nombre de aquí (también las que hoy no se han recogido y vienen de ayer).
    for set_id, fila in index_sets.items():
        if es_japonesa(set_id) and NOMBRES_JA.get(set_id[len(JAPON):]):
            index_sets[set_id] = [NOMBRES_JA[set_id[len(JAPON):]]] + list(fila[1:])
    escribir(os.path.join(DATA, "index", "cards.json"), {"updated": hoy, "sets": index_sets, "cards": index_cards})
    # Índice pequeño de expansiones para «Añadir expansión» de la app y la web (las que TCGdex aún no tiene salen
    # de aquí) y los idiomas que aún no tienen imágenes («Próximamente»).
    try:
        sets_previo = json.load(open(os.path.join(DATA, "index", "sets.json"))).get("sets", {})
    except (OSError, ValueError):
        sets_previo = {}
    totales = Counter(f[1] for f in index_cards)
    sets_json = {}
    for set_id, (nombre, serie, lang) in index_sets.items():
        e = {"name": nombre, "serie": serie, "lang": lang, "total": totales[set_id]}
        if set_id in resultados:
            ficha = resultados[set_id][0]
            if ficha.get("pendientes"):
                e["pendientes"] = ficha["pendientes"]
            if ficha.get("fuente"):
                e["fuente"] = ficha["fuente"]
            e["official"] = ficha.get("official") or 0
        else:
            e = {**sets_previo.get(set_id, {}), **e}
        sets_json[set_id] = e
    escribir(os.path.join(DATA, "index", "sets.json"), {"updated": hoy, "sets": sets_json,
                                                        "excluidas": sorted(EXCLUIDAS - set(index_sets))})
    # Los nombres en otros idiomas: los de hoy sobre los de ayer (si un idioma ha fallado, se quedan los de ayer).
    idiomas_path = os.path.join(DATA, "index", "nombres.json")
    try:
        nombres_ayer = json.load(open(idiomas_path))
    except (OSError, ValueError):
        nombres_ayer = {}
    nombres_hoy = {cid: n for r in resultados.values() for cid, n in r[4].items()}
    idiomas = {}
    for fila in index_cards:
        n = {**nombres_ayer.get(fila[0], {}), **nombres_hoy.get(fila[0], {})}
        if n:
            idiomas[fila[0]] = n
    escribir(idiomas_path, idiomas)
    escribir(nombres_path, {"sets": NOMBRES_JA, "series": SERIES_JA})
    escribir(pokedex_path, POKEDEX)
    print(f"\n{len(index_sets)} expansiones ({len(fallos)} con los datos del día anterior), "
          f"{len(index_cards)} cartas en {time.time() - inicio:.0f} s")
    informe(hoy, index_sets, index_cards, sets_ayer, filas_ayer, resultados, inicio)


def Lang_archivo(set_id):
    """Nombre del archivo de una expansión en sets/ (sin «.json»)."""
    return set_id.replace(":", "_")


def informe(hoy, index_sets, index_cards, sets_ayer, filas_ayer, resultados, inicio):
    """data/informe.json: todo lo que ha pasado hoy (lo manda por correo scripts/informe.py)."""
    antes = {f[0]: f for filas_set in filas_ayer.values() for f in filas_set}

    def fuente(img):
        if img == 1:
            return "TCGdex"
        if not img:
            return "sin imagen"
        if isinstance(img, str) and img.startswith("~"):
            return "provisional"
        if imagenes.baja(img):
            return "pokemon.com (baja resolución)"
        for k, v in (("limitless", "Limitless"), ("tcgdex", "TCGdex"), ("pokemontcg", "pokemontcg.io"),
                     ("pokellector", "Pokellector")):
            if k in img:
                return v
        return "otra"

    nuevas = [[f[0], f[1], f[2], f[3] + (f" ({f[7]})" if len(f) > 7 and f[7] else ""), fuente(f[6]),
               f[6] if isinstance(f[6], str) else None]
              for f in index_cards if f[0] not in antes]
    mejoradas = [[f[0], f[1], f[2], f[3], fuente(antes[f[0]][6]), fuente(f[6])] for f in index_cards
                 if f[0] in antes and fuente(antes[f[0]][6]) != fuente(f[6])]
    baja = {}
    for f in index_cards:
        if isinstance(f[6], str) and imagenes.baja(f[6]):
            baja.setdefault(f[1], []).append(f"{f[2]} {f[3]}")
    INFORME["expansiones_nuevas"] = [
        {"id": sid, "name": index_sets[sid][0], "lang": index_sets[sid][2],
         "cartas": sum(1 for f in index_cards if f[1] == sid),
         "fuente": "Limitless" if (resultados.get(sid) and any("limitless" in str(c.get("img")) for c in resultados[sid][0]["cards"][:1])) else "TCGdex",
         "pendientes": INFORME["pendientes"].get(sid, [])}
        for sid in index_sets if sid not in sets_ayer]
    # Lo que ha salido y aún no tenemos (solo en la pasada de la mañana, completa).
    if not REPASO and not SOLO:
        try:
            abreviaturas = {v for v in CODIGOS.values()}
            ahora = {fuentes.plano(n) for n in [v[0] for v in index_sets.values()]}
            for e in fuentes.nuevas_en_limitless(abreviaturas | set(imagenes.LIMITLESS_SETS.values()), hoy):
                if fuentes.plano(e["name"]) not in ahora:
                    INFORME["nuevas_fuera"].append(e)
            usados = {c.get("cm") for r in resultados.values() for c in r[0]["cards"]}
            INFORME["nuevas_fuera"] += fuentes.nuevas_en_cardmarket(CARDMARKET, usados, hoy)
            INFORME["nuevas_fuera"] += fuentes.nuevas_en_wikidex([v[0] for v in index_sets.values()], hoy)
        except Exception as e:
            print(f"::warning title=informe::no se pudo mirar lo nuevo de fuera: {e}")
    escribir(os.path.join(DATA, "informe.json"), {
        "fecha": hoy, "repaso": REPASO, "solo": sorted(SOLO), "segundos": round(time.time() - inicio),
        "expansiones": len(index_sets), "cartas": len(index_cards),
        "con_precio": sum(1 for f in index_cards if f[5] is not None),
        "cartas_nuevas": nuevas, "imagenes_cambiadas": mejoradas, "baja_resolucion": baja,
        "excluidas": sorted(EXCLUIDAS), **INFORME})
    print(f"Informe: {len(nuevas)} cartas nuevas, {len(INFORME['expansiones_nuevas'])} expansiones nuevas, "
          f"{len(INFORME['esperan'])} esperando, {sum(len(v) for v in INFORME['retenidas'].values())} cartas retenidas, "
          f"{sum(len(v) for v in baja.values())} en baja resolución, {len(INFORME['nuevas_fuera'])} vistas fuera")


if __name__ == "__main__":
    main()
