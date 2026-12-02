#!/usr/bin/env python3
"""Correo con el informe del día: todo lo que ha hecho el robot (data/informe.json, de recoger_precios.py) y los logos
(data/logos.json, de logos.py).

- Cartas que han entrado: TODAS, por expansión, con su imagen y de dónde ha salido.
- Expansiones nuevas publicadas, y las que ha visto y aún esperan (datos o imágenes), con el motivo.
- Lo que ha salido fuera (Limitless, Cardmarket, WikiDex) y aún no tenemos.
- Imágenes en baja resolución (de momento) y las que han cambiado hoy (mejoradas).
- Idiomas que aún no tienen imágenes («Próximamente» en la app), cartas añadidas que TCGdex no tenía, nombres
  traducidos, precios enlazados por orden, cartas retenidas sin imagen, logos provisionales y fallos.

Se manda con Resend (secreto RESEND_API_KEY del repositorio). Sin el secreto, solo se escribe en el registro de la
ejecución (y en el resumen de GitHub Actions).

Uso:  python3 scripts/informe.py [carpeta de datos]
"""
import html
import json
import os
import re
import sys
import urllib.request

DATA = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "data")
DE = os.environ.get("INFORME_DE", "Robot de TradeoTCG <robot@tradeotcg.com>")
PARA = os.environ.get("INFORME_PARA", "soporte@tradeotcg.com")
CDN = "https://img.tradeotcg.com/cards"
MINIATURAS = 400   # como mucho, para que el correo no se corte (las demás cartas van igual, en la lista)


def esc(t):
    return html.escape(str(t if t is not None else ""))


def main():
    inf = json.load(open(os.path.join(DATA, "informe.json")))
    try:
        logos = json.load(open(os.path.join(DATA, "logos.json")))
    except (OSError, ValueError):
        logos = {}
    try:
        sets = json.load(open(os.path.join(DATA, "index", "cards.json")))["sets"]
    except (OSError, ValueError, KeyError):
        sets = {}
    nombre = lambda sid: (sets.get(sid) or [sid])[0]

    partes, texto = [], []

    def seccion(titulo, filas, vacio=None):
        if not filas and vacio is None:
            return
        partes.append(f'<h3 style="margin:22px 0 6px">{esc(titulo)}</h3>')
        texto.append(f"\n## {titulo}")
        if not filas:
            partes.append(f'<p style="color:#888;margin:0">{esc(vacio)}</p>')
            texto.append(vacio)
            return
        partes.append('<ul style="margin:0;padding-left:18px">' + "".join(f"<li>{f}</li>" for f in filas) + "</ul>")
        texto.extend("- " + html.unescape(re.sub(r"<[^>]+>", "", f)) for f in filas)

    # ---------- resumen ----------
    nuevas = inf.get("cartas_nuevas", [])
    esperan = inf.get("esperan", [])
    baja = inf.get("baja_resolucion", {})
    n_baja = sum(len(v) for v in baja.values())
    resumen = (f"{len(nuevas)} cartas nuevas · {len(inf.get('expansiones_nuevas', []))} expansiones nuevas · "
               f"{len(esperan)} esperando · {n_baja} imágenes en baja resolución · "
               f"{inf.get('expansiones')} expansiones y {inf.get('cartas')} cartas en total "
               f"({inf.get('con_precio')} con precio)")
    texto.append(f"# Informe del robot, {inf.get('fecha')}" + (" (repaso de la tarde)" if inf.get("repaso") else ""))
    texto.append(resumen)

    # ---------- expansiones ----------
    seccion("Expansiones nuevas publicadas", [
        f"<b>{esc(e['name'])}</b> ({esc(e['id'])}, {esc(e['lang'])}): {e['cartas']} cartas, desde {esc(e['fuente'])}"
        + (f" · idiomas aún sin imágenes (Próximamente): {esc(', '.join(e['pendientes']))}" if e.get("pendientes") else "")
        for e in inf.get("expansiones_nuevas", [])], "Ninguna hoy.")
    seccion("Vistas y esperando (aún no se publican)", [
        f"<b>{esc(e.get('name') or e.get('id'))}</b> ({esc(e.get('id'))}"
        + (f", sale {esc(e['fecha'])}" if e.get("fecha") else "") + f"): {esc(e.get('motivo'))}"
        + (f" · {e['con_imagen']}/{e['cartas']} con imagen" if e.get("cartas") else "") + f" · {esc(e.get('fuente'))}"
        for e in esperan], "Nada esperando.")
    fuera = []
    for e in inf.get("nuevas_fuera", []):
        if e["fuente"] == "Cardmarket":
            fuera.append(f"Cardmarket: expansión {e['expansion']} dada de alta el {esc(e['fecha'])}, {e['cartas']} cartas "
                         f"({esc(', '.join(e['ejemplos']))}…) y no tenemos ninguna")
        elif e["fuente"] == "WikiDex":
            fuera.append(f'WikiDex: <a href="{esc(e["url"])}">{esc(e["titulo"])}</a> (página del {esc(e["fecha"])})')
        else:
            fuera.append(f"{esc(e['fuente'])}: {esc(e['name'])} ({esc(e.get('code'))}), sale {esc(e.get('fecha'))}")
    seccion("Ha salido fuera y aún no la tenemos", fuera, "Nada nuevo fuera.")
    pend = inf.get("pendientes", {})
    seccion("Idiomas sin imágenes todavía (en la app: «Próximamente»)",
            [f"{esc(nombre(s))}: {esc(', '.join(l))}" for s, l in pend.items()], "Ninguno.")

    # ---------- cartas ----------
    por_set = {}
    for c in nuevas:
        por_set.setdefault(c[1], []).append(c)
    partes.append(f'<h3 style="margin:22px 0 6px">Cartas que han entrado hoy: {len(nuevas)}</h3>')
    texto.append(f"\n## Cartas que han entrado hoy: {len(nuevas)}")
    if not nuevas:
        partes.append('<p style="color:#888;margin:0">Ninguna.</p>')
    mostradas = 0
    for sid, cs in por_set.items():
        lang = (sets.get(sid) or [None, None, "es"])[2]
        partes.append(f'<p style="margin:14px 0 4px"><b>{esc(nombre(sid))}</b> <span style="color:#888">· {len(cs)} '
                      f'{"carta" if len(cs) == 1 else "cartas"}</span></p>')
        texto.append(f"{nombre(sid)} ({len(cs)}):")
        filas = []
        serie = (sets.get(sid) or [None, None])[1]
        for cid, _, num, name, fuente, url in cs:
            if not url and fuente == "TCGdex" and serie:
                url = (f"https://assets.tcgdex.net/ja/{serie}/{sid[3:]}/{num}/low.webp" if sid.startswith("ja-")
                       else f"https://assets.tcgdex.net/{lang}/{serie}/{sid}/{num}/low.webp")
            mini = ""
            if url and mostradas < MINIATURAS:
                mini = f'<img src="{esc(url.lstrip("~"))}" width="44" style="vertical-align:middle;border-radius:3px;margin-right:6px">'
                mostradas += 1
            filas.append(f"<tr><td>{mini}</td><td>{esc(num)}</td><td>{esc(name)}</td>"
                         f'<td style="color:#888">{esc(fuente)}</td></tr>')
            texto.append(f"  {num} {name} · {fuente}")
        partes.append('<table style="border-collapse:collapse;font-size:13px">' + "".join(filas) + "</table>")

    if inf.get("energias") or inf.get("excluidas"):
        seccion("Energías fuera (no se publican)",
                [f"{inf.get('energias', 0)} cartas de energía quitadas de sus expansiones"]
                + ([f"Expansiones solo de energías, escondidas: {esc(', '.join(inf['excluidas']))}"] if inf.get("excluidas") else []))
    seccion("Cartas que no tenía TCGdex y se han añadido (Limitless)",
            [f"{esc(nombre(s))}: {esc(', '.join(v))}" for s, v in inf.get("huecos", {}).items()])
    seccion("Nombres puestos en español (TCGdex solo los tenía en inglés)",
            [f"{esc(nombre(s))}: {esc('; '.join(v))}" for s, v in inf.get("nombres_es", {}).items()])
    seccion("Cartas retenidas: aún sin su imagen (no se publican hasta tenerla)",
            [f"{esc(nombre(s))}: {esc(', '.join(v))}" for s, v in inf.get("retenidas", {}).items()], "Ninguna.")

    # ---------- imágenes y precios ----------
    seccion(f"Imágenes en baja resolución de momento: {n_baja}",
            [f"{esc(nombre(s))}: {len(v)} ({esc(', '.join(v[:12]))}{'…' if len(v) > 12 else ''})" for s, v in baja.items()],
            "Ninguna.")
    cambiadas = inf.get("imagenes_cambiadas", [])
    seccion(f"Imágenes cambiadas hoy: {len(cambiadas)}",
            [f"{esc(nombre(c[1]))} {esc(c[2])} {esc(c[3])}: {esc(c[4])} → {esc(c[5])}" for c in cambiadas[:300]]
            + ([f"y {len(cambiadas) - 300} más"] if len(cambiadas) > 300 else []))
    seccion("Precios enlazados por el orden de Cardmarket",
            [f"{esc(nombre(s))}: cartas {esc(', '.join(v))}" for s, v in inf.get("por_orden", {}).items()])

    # ---------- logos y fallos ----------
    info = logos.get("info", {})
    aprox = sorted(s for s in sets if info.get(s, {}).get("aprox"))
    seccion(f"Logos provisionales (el de su serie): {len(aprox)}",
            [f"{esc(nombre(s))} ({esc(s)})" for s in aprox[:80]] + ([f"y {len(aprox) - 80} más"] if len(aprox) > 80 else []),
            "Todas con su logo.")
    seccion("Fallos (se quedan con los datos de ayer)",
            [f"{esc(nombre(s))}: {esc(m)}" for s, m in inf.get("fallos", {}).items()], "Ninguno.")

    cuerpo = (f'<div style="font-family:-apple-system,Helvetica,Arial,sans-serif;font-size:14px;color:#1d1d1f">'
              f'<p><b>{esc(resumen)}</b></p>' + "".join(partes) + "</div>")
    asunto = (f"Robot {inf.get('fecha')}: {len(nuevas)} cartas nuevas"
              + (f", {len(inf.get('expansiones_nuevas', []))} expansiones nuevas" if inf.get("expansiones_nuevas") else "")
              + (f", {len(esperan)} esperando" if esperan else "")
              + (" (repaso)" if inf.get("repaso") else ""))

    print("\n".join(texto))
    resumen_gh = os.environ.get("GITHUB_STEP_SUMMARY")
    if resumen_gh:
        with open(resumen_gh, "a", encoding="utf-8") as f:
            f.write("\n".join(texto) + "\n")

    # En el repaso de la tarde, solo si ha pasado algo.
    if inf.get("repaso") and not (nuevas or inf.get("expansiones_nuevas") or cambiadas):
        print("Repaso sin novedades: no se manda correo.")
        return
    clave = os.environ.get("RESEND_API_KEY")
    if not clave:
        print("::warning title=informe::sin RESEND_API_KEY: el informe no se manda por correo (está arriba en el registro)")
        return
    req = urllib.request.Request("https://api.resend.com/emails", method="POST",
                                 data=json.dumps({"from": DE, "to": [PARA], "subject": asunto, "html": cuerpo}).encode(),
                                 headers={"Authorization": f"Bearer {clave}", "Content-Type": "application/json",
                                          "User-Agent": "tradeo-precios"})
    with urllib.request.urlopen(req, timeout=60) as r:
        print(f"Informe mandado a {PARA} ({r.status})")


if __name__ == "__main__":
    main()
