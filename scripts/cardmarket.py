"""Precios directamente de Cardmarket, y los productos de Cardmarket que TCGdex pone mal o no pone.

poner_precios(): el precio de cada carta, de la guía de Cardmarket (TCGdex la copia, pero con retraso).
enlazar(): las cartas que TCGdex deja sin producto, por su nombre en inglés.
corregir(): las que TCGdex les pone el producto de otra versión:

En expansiones recién salidas (y en bastantes antiguas) TCGdex le da a la versión secreta de una carta el producto de
Cardmarket de la normal: Growlithe 106/103 (Rara Ilustración) de Dominio Delta salía con el de Growlithe 018 (común),
así que su precio era 0,04 € en vez de 9 € y el enlace llevaba a la otra carta.

Se nota porque varias cartas de la misma expansión comparten producto. Cardmarket publica cada día su catálogo y su
guía de precios (archivos públicos, ver CATALOGO y GUIA): en el catálogo, cada versión de una carta es un producto
distinto con la misma «metacarta» (el mismo texto) y la misma expansión, y se dan de alta en el orden del número de
la carta. Así que, si un grupo de cartas con el mismo nombre comparte producto y en Cardmarket hay exactamente tantas
versiones como cartas, se reparten: la de número más bajo (la normal) se queda la versión más barata y las demás van
en el orden en que Cardmarket las dio de alta; y se les pone el precio de la guía de Cardmarket. Si no cuadra (Pico Legendario 096/097 son dos cartas y un solo producto), se deja como está.
"""
import datetime
import json
import re
import time
import urllib.request
from collections import defaultdict

CATALOGO = "https://downloads.s3.cardmarket.com/productCatalog/productList/products_singles_6.json"
GUIA = "https://downloads.s3.cardmarket.com/productCatalog/priceGuide/price_guide_6.json"
UA = {"User-Agent": "tradeo-precios (https://github.com/SergiosDiaz/tradeo-precios)"}


class Catalogo:
    def __init__(self, productos, guia):
        self.producto = {p["idProduct"]: p for p in productos}
        self.versiones = defaultdict(list)   # (expansión, metacarta) -> productos, del más antiguo al más nuevo
        for p in productos:
            self.versiones[(p.get("idExpansion"), p.get("idMetacard"))].append(p["idProduct"])
        self.expansion = defaultdict(list)  # expansión -> productos
        for p in productos:
            self.expansion[p.get("idExpansion")].append(p["idProduct"])
        for v in self.versiones.values():
            v.sort()
        self.guia = {g["idProduct"]: g for g in guia}

    def precios(self, id_producto):
        """[tendencia, media 1 día, 7 días, 30 días] como los de TCGdex (normal y, si no hay, holo)."""
        g = self.guia.get(id_producto) or {}

        def pick(*keys):
            for k in keys:
                for clave in (k, f"{k}-holo"):
                    if g.get(clave):
                        return round(g[clave], 2)
            return None
        return [pick("trend", "avg30", "avg"), pick("avg1"), pick("avg7"), pick("avg30")]


def cargar():
    """Catálogo y guía de precios de Cardmarket, o None si no se pueden descargar (entonces se usan los precios de
    TCGdex y no se corrige nada)."""
    error = None
    for intento in range(4):
        try:
            datos = []
            for url in (CATALOGO, GUIA):
                with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180) as r:
                    datos.append(json.load(r))
            cat = Catalogo(datos[0]["products"], datos[1]["priceGuides"])
            print(f"Cardmarket: {len(cat.producto)} productos, {len(cat.guia)} precios")
            return cat
        except Exception as e:
            error = e
            time.sleep(30 * (intento + 1))
    print(f"::warning title=Cardmarket::no se pudo descargar su catálogo; las cartas corregidas se quedan con el "
          f"producto y el precio de ayer: {error}")
    return None


def _numero(c):
    n = c["num"]
    return (0, int(n), "") if n.isdigit() else (1, 0, n)


def _a_la_vez(cat, versiones):
    """Si Cardmarket dio de alta todas esas versiones con menos de un año de diferencia (las muy antiguas no tienen
    fecha, «0000-00-00»: valen si ninguna la tiene)."""
    fechas = [cat.producto[i].get("dateAdded", "")[:10] for i in versiones]
    conocidas = [f for f in fechas if f[:4].isdigit() and f[:4] != "0000"]
    if not conocidas:
        return True
    if len(conocidas) != len(fechas):
        return False
    try:
        dias = [datetime.date.fromisoformat(f) for f in conocidas]
    except ValueError:
        return False
    return (max(dias) - min(dias)).days <= 365


def _repartir(grupo, versiones, cat, cambios):
    """Da a cada carta del grupo (ordenado por número) una de las versiones de Cardmarket, con su precio."""
    barata = min(versiones, key=lambda i: (cat.precios(i)[0] is None, cat.precios(i)[0] or 0, i))
    versiones = [barata] + [i for i in versiones if i != barata]
    for c, nuevo in zip(grupo, versiones):
        if c.get("cm") == nuevo:
            continue
        precios = cat.precios(nuevo)
        c["cm"] = nuevo
        c["price"], c["p1"], c["p7"], c["p30"] = precios
        cambios[c["id"]] = precios


def corregir(set_id, cards, cat):
    """Reparte los productos repetidos de una expansión. Cambia las cartas (cm y precios) en el sitio y devuelve
    {id de carta: precios nuevos} de las que ha cambiado."""
    if not cat:
        return {}
    grupos = defaultdict(list)
    for c in cards:
        if c.get("cm"):
            grupos[c["cm"]].append(c)
    cambios, dudosos = {}, []
    for cm, grupo in grupos.items():
        if len(grupo) < 2:
            continue
        grupo.sort(key=_numero)
        p = cat.producto.get(cm)
        versiones = cat.versiones.get((p.get("idExpansion"), p.get("idMetacard")), []) if p else []
        # Solo con números normales: en las promos (SM04, SM76, SM81) o las variantes con letra (43a, RC9) la de número
        # más bajo no tiene por qué ser la normal.
        # Y solo si Cardmarket las dio de alta a la vez (menos de un año entre la primera y la última): un producto
        # añadido años después (Mareep 75/76 de sm8: 2018 y 2023) suele ser otra edición, no la carta que falta.
        if (len({c["name"] for c in grupo}) != 1 or len(versiones) != len(grupo)
                or not all(c["num"].isdigit() for c in grupo) or not _a_la_vez(cat, versiones)):
            dudosos.append("/".join(c["num"] for c in grupo))
            continue
        # La normal (la de número más bajo) se queda la versión más barata: en Eclipse Cósmico (sm12) Cardmarket dio
        # de alta las normales después de las secretas, y en orden el Pikachu 241 secreto se quedaba con el de 1 €.
        # Las demás, en el orden de Cardmarket (en Dominio Delta, la 138 Rara Ilustración Especial antes que la 141).
        _repartir(grupo, versiones, cat, cambios)
    if cambios:
        print(f"{set_id}: {len(cambios)} cartas con el producto de Cardmarket de otra versión, corregidas")
    if dudosos:
        print(f"{set_id}: productos de Cardmarket repetidos sin corregir (no cuadran con Cardmarket): {', '.join(dudosos)}")
    return cambios


def poner_precios(cards, cat, ayer):
    """El precio de hoy de cada carta, directamente de la guía de Cardmarket. TCGdex no tiene precios propios: copia
    esa misma guía, pero a veces con uno o más días de retraso, o a medio actualizar. Las que no tienen producto hoy
    (TCGdex llega a medio actualizar) usan el de ayer; las que no salen en la guía se quedan con el precio de TCGdex.
    Cambia las cartas en el sitio y devuelve {id de carta: precios nuevos} de las que han cambiado."""
    if not cat:
        return {}
    cambios = {}
    for c in cards:
        if not c.get("cm") and (ayer.get(c["id"]) or {}).get("cm") in cat.guia:
            c["cm"] = ayer[c["id"]]["cm"]
        if c.get("cm") not in cat.guia:
            continue
        precios = cat.precios(c["cm"])
        if precios[0] is None or precios == [c.get(k) for k in ("price", "p1", "p7", "p30")]:
            continue
        c["price"], c["p1"], c["p7"], c["p30"] = precios
        cambios[c["id"]] = precios
    return cambios


TIPOS = {"G": "grass", "R": "fire", "W": "water", "L": "lightning", "P": "psychic", "F": "fighting", "D": "darkness",
         "M": "metal", "C": "colorless", "Y": "fairy", "N": "dragon"}


def _nombre(n):
    """Nombre para comparar los de TCGdex y Cardmarket: «Nidoran [F] [Find a Friend | Gnaw]» y «Nidoran♀» -> «nidoran♀»,
    «MVenusaur EX [Crisis Vine]» y «M Venusaur-EX» -> «mvenusaurex», «Bubbly [W] Energy» y «Bubbly Water Energy» ->
    «bubblywaterenergy»."""
    if "Energy" in n:
        n = re.sub(r"\[([A-Z])\]", lambda m: TIPOS.get(m.group(1), m.group(0)), n)
    n = n.replace("[F]", "♀").replace("[M]", "♂")
    n = re.sub(r"\[[^\]]*\]", "", n).lower()   # los ataques: «[Find a Friend | Gnaw]»
    return re.sub(r"[^\w♀♂]", "", n)


def enlazar(set_id, cards, cat, ingles):
    """Las cartas a las que TCGdex no les pone producto de Cardmarket (unas 800: Disposición del Profesor Oak 201 y 233
    de Eclipse Cósmico, Nidoran♀ de Dominio Delta…) y que sí están en Cardmarket. Se busca entre los productos de la
    misma expansión que no tiene ninguna carta, por el nombre en inglés (`ingles`: id de carta -> nombre): solo si hay
    tantos productos con ese nombre como cartas sin producto, con número normal y dados de alta a la vez que el resto de la expansión; se reparten
    como en corregir(). Cambia las cartas en el sitio y devuelve {id de carta: precios} de las enlazadas."""
    if not cat:
        return {}
    sueltas = [c for c in cards if not c.get("cm") and ingles.get(c["id"])]
    expansiones = defaultdict(int)
    for c in cards:
        if c.get("cm") in cat.producto:
            expansiones[cat.producto[c["cm"]]["idExpansion"]] += 1
    if not sueltas or not expansiones:
        return {}
    expansion, n = max(expansiones.items(), key=lambda e: e[1])
    if n * 2 < sum(expansiones.values()):
        return {}   # las cartas de la expansión están repartidas por varias de Cardmarket (promos): no se sabe cuál
    usados = {c["cm"] for c in cards if c.get("cm")}
    # Un producto de la expansión que sí tiene carta: los que se enlacen tienen que ser de la misma época (no una
    # reedición de años después).
    referencia = min(i for i in usados if i in cat.producto and cat.producto[i]["idExpansion"] == expansion)
    libres = defaultdict(list)
    for i in cat.expansion.get(expansion, ()):
        if i not in usados:
            libres[_nombre(cat.producto[i]["name"])].append(i)
    grupos = defaultdict(list)
    for c in sueltas:
        grupos[_nombre(ingles[c["id"]])].append(c)
    cambios = {}
    for nombre, grupo in grupos.items():
        versiones = libres.get(nombre, [])
        # Y versiones de una misma carta (el mismo texto): las seis Arceus LV.X de Platino Arceus son seis cartas
        # distintas, y no se sabe cuál es cuál.
        if (len(versiones) != len(grupo) or not all(c["num"].isdigit() for c in grupo)
                or len({cat.producto[i].get("idMetacard") for i in versiones}) != 1
                or not _a_la_vez(cat, versiones + [referencia])):
            continue
        grupo.sort(key=_numero)
        _repartir(grupo, sorted(versiones), cat, cambios)
    if cambios:
        print(f"{set_id}: {len(cambios)} cartas sin producto de Cardmarket en TCGdex, enlazadas")
    return cambios


def por_orden(set_id, cards, cat):
    """Lo que enlazar() y corregir() no arreglan, por el orden: en las expansiones recientes Cardmarket da de alta los
    productos en el orden del número de la carta (Dominio Delta: 141 cartas, 141 productos, del 918830 al 918970).
    Si la expansión principal de Cardmarket tiene exactamente tantos productos como cartas (todas con número normal) y
    casi todas las que ya están enlazadas coinciden con ese orden, cada carta se queda el producto de su posición: así
    entran las que no tenían (Lámpara de Aventuras 090: «Adventuring Lantern» en Cardmarket) y se separan las que
    compartían (Pico Legendario 096 y 097). Cambia las cartas en el sitio y devuelve {id de carta: precios}."""
    if not cat or not cards or not all(c["num"].isdigit() for c in cards):
        return {}
    expansiones = defaultdict(int)
    for c in cards:
        if c.get("cm") in cat.producto:
            expansiones[cat.producto[c["cm"]]["idExpansion"]] += 1
    if not expansiones:
        return {}
    expansion, n = max(expansiones.items(), key=lambda e: e[1])
    productos = sorted(cat.expansion.get(expansion, ()))
    if len(productos) != len(cards) or n < len(cards) * 0.8:
        return {}
    orden = sorted(cards, key=_numero)
    repetidos = defaultdict(int)
    for c in cards:
        repetidos[c.get("cm")] += 1
    enlazadas = [(i, c) for i, c in enumerate(orden) if c.get("cm") in cat.producto and repetidos[c["cm"]] == 1]
    iguales = sum(1 for i, c in enlazadas if productos[i] == c["cm"])
    if not enlazadas or iguales < len(enlazadas) * 0.97:
        return {}
    # Solo las que no tienen producto o comparten uno con otra carta; las que ya tienen el suyo no se tocan (en Héroes
    # Ascendentes Cardmarket dio de alta algunas parejas al revés: 276/277, 291/292).
    propios = {c["cm"] for i, c in enlazadas}
    cambios = {}
    for c, nuevo in zip(orden, productos):
        if c.get("cm") == nuevo or (c.get("cm") in cat.producto and repetidos[c["cm"]] == 1) or nuevo in propios:
            continue
        precios = cat.precios(nuevo)
        c["cm"] = nuevo
        c["price"], c["p1"], c["p7"], c["p30"] = precios
        cambios[c["id"]] = precios
    if cambios:
        print(f"{set_id}: {len(cambios)} cartas enlazadas a Cardmarket por orden")
    return cambios


def nueva_por_orden(set_id, cards, cat, usados, fecha, nombre_en):
    """Producto de Cardmarket para una expansión que TCGdex no tiene (las japonesas de Limitless): la expansión de
    Cardmarket con exactamente tantos productos como cartas, dada de alta entre dos meses antes de la salida y hoy, de
    la que no tenemos ninguna carta; y solo si los nombres cuadran en el mismo orden (nombre_en(carta) -> nombre en
    inglés o en español del Pokémon, que casi siempre es el mismo). Cambia las cartas y devuelve {id: precios}."""
    if not cat or not cards or not all(c["num"].isdigit() for c in cards):
        return {}
    desde = (dt_fecha(fecha) - datetime.timedelta(days=60)).isoformat() if fecha else "0000"
    orden = sorted(cards, key=_numero)
    candidatas = []
    for exp, productos in cat.expansion.items():
        # Las secretas suelen llegar después (en Cardmarket y en Limitless): las primeras, en orden, son las de la lista.
        if not len(cards) <= len(productos) <= len(cards) * 2 or any(i in usados for i in productos):
            continue
        if min(cat.producto[i].get("dateAdded", "")[:10] for i in productos) < desde:
            continue
        productos = sorted(productos)
        # Por el número de la carta (la 108 es el producto 108.º), no por la posición: así no se descuadra cuando
        # faltan cartas en medio (las energías 105-107 de Aura Seeker no se publican).
        if all(int(c["num"]) <= len(productos) for c in orden):
            pares = [(c, productos[int(c["num"]) - 1]) for c in orden]
        else:
            pares = list(zip(orden, productos))
        con = [(c, i) for c, i in pares if nombre_en(c)]
        iguales = sum(1 for c, i in con if _nombre(nombre_en(c)) == _nombre(cat.producto[i]["name"]))
        if con and iguales >= len(con) * 0.6:
            candidatas.append(pares)
    if len(candidatas) != 1:
        return {}
    cambios = {}
    for c, nuevo in candidatas[0]:
        precios = cat.precios(nuevo)
        c["cm"] = nuevo
        c["price"], c["p1"], c["p7"], c["p30"] = precios
        cambios[c["id"]] = precios
    print(f"{set_id}: {len(cambios)} cartas enlazadas a Cardmarket por orden (expansión nueva)")
    return cambios


def dt_fecha(texto):
    return datetime.date.fromisoformat(texto[:10])


def enlazar_huecos(set_id, cards, nuevas, cat, ingles):
    """Las cartas que el robot ha añadido a una expansión de TCGdex (promos que TCGdex no tenía): el producto libre de
    la expansión principal de Cardmarket con su mismo nombre en inglés, si hay exactamente uno. Sin mirar la fecha de
    alta (las promos se van dando de alta durante años). Devuelve {id de carta: precios}."""
    if not cat or not nuevas:
        return {}
    expansiones = defaultdict(int)
    for c in cards:
        if c.get("cm") in cat.producto:
            expansiones[cat.producto[c["cm"]]["idExpansion"]] += 1
    if not expansiones:
        return {}
    expansion = max(expansiones.items(), key=lambda e: e[1])[0]
    usados = {c["cm"] for c in cards if c.get("cm")}
    libres = defaultdict(list)
    for i in cat.expansion.get(expansion, ()):
        if i not in usados:
            libres[_nombre(cat.producto[i]["name"])].append(i)
    cambios = {}
    for c in cards:
        if c["id"] not in nuevas or c.get("cm") or not ingles.get(c["id"]):
            continue
        hits = libres.get(_nombre(ingles[c["id"]]), [])
        if len(hits) == 1:
            precios = cat.precios(hits[0])
            c["cm"] = hits[0]
            c["price"], c["p1"], c["p7"], c["p30"] = precios
            cambios[c["id"]] = precios
    if cambios:
        print(f"{set_id}: {len(cambios)} cartas añadidas desde Limitless, enlazadas a Cardmarket")
    return cambios


def nueva_por_nombre(set_id, cards, cat, usados, desde):
    """Producto de Cardmarket por el nombre para una colección que TCGdex no tiene (McDonald's): la expansión de
    Cardmarket con tantos productos como cartas, dada de alta desde `desde` y de la que no tenemos ninguna, en la que
    cada carta tiene exactamente un producto con su nombre (los Pokémon se llaman igual en español y en inglés casi
    siempre). Solo si casi todas cuadran. Devuelve {id: precios}."""
    if not cat or not cards:
        return {}
    for exp, productos in cat.expansion.items():
        if len(productos) != len(cards) or any(i in usados for i in productos):
            continue
        if min(cat.producto[i].get("dateAdded", "")[:10] for i in productos) < desde:
            continue
        por_nombre = defaultdict(list)
        for i in productos:
            por_nombre[_nombre(cat.producto[i]["name"])].append(i)
        pares = [(c, por_nombre[_nombre(c["name"])][0]) for c in cards if len(por_nombre.get(_nombre(c["name"]), [])) == 1]
        if len(pares) < len(cards) * 0.8:
            continue
        cambios = {}
        for c, i in pares:
            precios = cat.precios(i)
            c["cm"] = i
            c["price"], c["p1"], c["p7"], c["p30"] = precios
            cambios[c["id"]] = precios
        print(f"{set_id}: {len(cambios)} cartas enlazadas a Cardmarket por el nombre (expansión {exp})")
        return cambios
    return {}
