# -*- coding: utf-8 -*-
"""Adaptador inicial OCRia-nano para actas antiguas (formato PADRES).
No sustituye el lector principal. Entrada: JSON de LiteParse/OCRia.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from statistics import median

OCR_DIR = Path(__file__).resolve().parents[1]
if str(OCR_DIR) not in sys.path:
    sys.path.insert(0, str(OCR_DIR))

from compartido.validacion import validar_formato_v19, validar_filiacion_v4


DPI = 300
TOLERANCIA_FILA_PT = 8.5  # ~35 px a 300 DPI


def normalizar(s):
    s = str(s or "").upper().strip()
    s = (
        s.replace("Á", "A")
        .replace("É", "E")
        .replace("Í", "I")
        .replace("Ó", "O")
        .replace("Ú", "U")
        .replace("Ü", "U")
    )
    return re.sub(r"\s+", " ", s)


def preparar_filas(page, dpi=DPI):
    factor = float(dpi) / 72.0
    items = []

    for it in page.get("text_items", []):
        txt = str(it.get("text") or "").strip()
        if not txt:
            continue

        x = float(it.get("x", 0))
        y = float(it.get("y", 0))
        w = float(it.get("width", 0))
        h = float(it.get("height", 0))

        items.append({
            "texto": txt,
            "norm": normalizar(txt),
            "x": x * factor,
            "y": y * factor,
            "w": w * factor,
            "h": h * factor,
            "cy": (y + h / 2) * factor,
            "confianza": it.get("confidence"),
        })

    items.sort(key=lambda z: (z["cy"], z["x"]))
    filas = []

    for item in items:
        destino = None

        # Asociar con la fila cuyo centro vertical esté más cerca.
        if filas:
            dist = [abs(item["cy"] - f["cy"]) for f in filas]
            idx = min(range(len(dist)), key=dist.__getitem__)

            if dist[idx] <= TOLERANCIA_FILA_PT * factor:
                destino = filas[idx]

        if destino is None:
            filas.append({"items": [item], "cy": item["cy"]})
        else:
            destino["items"].append(item)
            destino["cy"] = median(z["cy"] for z in destino["items"])

    for fila in filas:
        fila["items"].sort(key=lambda z: z["x"])

    return sorted(filas, key=lambda f: f["cy"])


def campo(valor, items, etiqueta, metodo="ocria_fila_formato_antiguo"):
    valor = (valor or "").strip()
    usados = [x for x in items if x.get("confianza") is not None]
    conf = median([float(x["confianza"]) for x in usados]) if usados else None
    cajas = list(items)
    geo = None

    if cajas:
        x1 = min(x["x"] for x in cajas)
        y1 = min(x["y"] for x in cajas)
        x2 = max(x["x"] + x["w"] for x in cajas)
        y2 = max(x["y"] + x["h"] for x in cajas)
        geo = [round(x1), round(y1), round(x2), round(y2)]

    return {
        "valor": valor or None,
        "confianza": conf,
        "pagina": 1,
        "metodo": metodo,
        "etiqueta_detectada": etiqueta,
        "estado": "requiere_confirmacion" if valor else "captura_manual",
        "validacion_humana": "pendiente",
        "geometria_valor": geo,
        "formato_valido": None,
        "detalle_validacion": (
            "Pendiente de validación semántica y confirmación humana"
            if valor else "No se detectó valor; no se infiere"
        ),
        "alternativas": [],
    }


def normalizar_campo_fecha(registro):
    """Normaliza DD/M/AAAA a DD/MM/AAAA y conserva la transcripción OCRia."""
    if not registro or not registro.get("valor"):
        return registro

    original = registro["valor"].strip()
    m = re.search(
        r"(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})(?!\d)",
        original,
    )

    if not m:
        registro["texto_original"] = original
        registro["formato_valido"] = False
        registro["detalle_validacion"] = (
            "No se identificó una fecha numérica completa; requiere revisión humana"
        )
        return registro

    dia, mes, anio = map(int, m.groups())

    try:
        fecha = datetime(anio, mes, dia)
    except ValueError:
        registro["texto_original"] = original
        registro["formato_valido"] = False
        registro["detalle_validacion"] = (
            "La fecha detectada no es válida; requiere revisión humana"
        )
        return registro

    registro["texto_original"] = original
    registro["valor"] = fecha.strftime("%d/%m/%Y")
    registro["formato_valido"] = True
    registro["detalle_validacion"] = (
        "Fecha numérica reconocida; pendiente de confirmación humana"
    )
    return registro


def aplicar_validaciones(resultado):
    """Aplica reglas compartidas sin alterar la extracción OCR ni confirmar datos."""

    campos_validables = {
        "folio",
        "oficialia",
        "numero_acta",
        "fecha_registro",
        "fecha_nacimiento",
        "nombre",
        "sexo",
        "lugar_nacimiento",
    }

    # Validación de campos principales.
    for clave, dato in resultado.get("campos", {}).items():
        if clave in campos_validables:
            ok, detalle = validar_formato_v19(clave, dato.get("valor"))
            dato["formato_valido"] = ok
            dato["detalle_validacion"] = detalle
            dato["estado"] = (
                "requiere_confirmacion" if ok else "captura_manual"
            )
            dato["validacion_humana"] = "pendiente"
        else:
            # No marcar como inválido un campo sin regla específica.
            dato.setdefault("formato_valido", None)
            dato.setdefault(
                "detalle_validacion",
                "Sin regla compartida específica; requiere confirmación humana",
            )
            dato["estado"] = (
                "requiere_confirmacion"
                if dato.get("valor") not in (None, "")
                else "captura_manual"
            )
            dato["validacion_humana"] = "pendiente"

    # Validar filiación únicamente en los campos con reglas existentes.
    filiacion = resultado.get("secciones", {}).get("filiacion", {})
    registros = filiacion.get("registros", [])
    validables = []

    for registro in registros:
        campos_registro = registro.get("campos", {})
        validables.append({
            "campos": {
                clave: dict(dato)
                for clave, dato in campos_registro.items()
                if clave in ("nombre", "nacionalidad")
            }
        })

    if validables:
        resultado_validado = validar_filiacion_v4({
            "registros": validables
        })

        for original, validado in zip(registros, resultado_validado["registros"]):
            original.setdefault("campos", {}).update(
                validado.get("campos", {})
            )

    return resultado


def extraer_valor_despues(fila, etiqueta, stop_labels=()):
    its = fila["items"]
    n = normalizar(etiqueta)
    idx = None

    for i, it in enumerate(its):
        if n in it["norm"]:
            idx = i
            break

    if idx is None:
        return None, []

    out = []
    for it in its[idx + 1:]:
        if any(normalizar(label) in it["norm"] for label in stop_labels):
            break
        out.append(it)

    return " ".join(x["texto"] for x in out).strip(), out


def buscar_fila(filas, etiqueta, desde=0):
    n = normalizar(etiqueta)

    for i, fila in enumerate(filas[desde:], start=desde):
        if any(n in it["norm"] for it in fila["items"]):
            return i, fila

    return None, None


def _items_geometricos(page, dpi=DPI):
    factor = float(dpi) / 72.0
    salida = []
    for raw in page.get("text_items", []):
        texto = str(raw.get("text") or "").strip()
        if not texto:
            continue
        try:
            x, y = float(raw.get("x", 0)), float(raw.get("y", 0))
            w, h = float(raw.get("width", 0)), float(raw.get("height", 0))
        except (TypeError, ValueError):
            continue
        salida.append({
            "texto": texto, "norm": normalizar(texto),
            "x": x * factor, "y": y * factor,
            "w": w * factor, "h": h * factor,
            "cx": (x + w / 2) * factor, "cy": (y + h / 2) * factor,
            "confianza": raw.get("confidence"),
        })
    return salida


def _buscar_item(items, etiquetas):
    etiquetas = [normalizar(x) for x in etiquetas]
    for it in items:
        if any((it["norm"].strip(" :") == e.strip(" :") if e == "FOLIO" else e in it["norm"]) for e in etiquetas):
            return it
    return None


def _valor_cerca(items, ancla, direccion="abajo", max_dist_pt=30, min_conf=0.0):
    """Selecciona detecciones próximas a una etiqueta, sin cruzar columnas."""
    if not ancla:
        return []
    max_px = max_dist_pt * DPI / 72.0
    candidatos = []
    for it in items:
        if it is ancla or float(it.get("confianza") or 0) < min_conf:
            continue
        dy = it["cy"] - ancla["cy"]
        # Evitar capturar texto de otras columnas o encabezados vecinos.
        limite_x = max(250.0, ancla["w"] * 1.2)
        if abs(it["cx"] - ancla["cx"]) > limite_x:
            continue
        if direccion == "abajo" and not (0 < dy <= max_px):
            continue
        if direccion == "arriba" and not (-max_px <= dy < 0):
            continue
        candidatos.append((abs(dy), it))
    if not candidatos:
        return []
    # Preferir la fila más cercana y agrupar detecciones de esa misma línea.
    candidatos.sort(key=lambda z: (z[0], z[1]["cx"]))
    mejor = candidatos[0][1]
    tolerancia = max(14.0, mejor["h"] * 0.9)
    fila = [it for _, it in candidatos if abs(it["cy"] - mejor["cy"]) <= tolerancia]
    return sorted(fila, key=lambda z: z["cx"])


def _campo_ancla(items, ancla, etiqueta, direccion="abajo", max_dist_pt=30,
                 min_conf=0.0, metodo="ocria_geometria_formato_nuevo"):
    valores = _valor_cerca(items, ancla, direccion, max_dist_pt, min_conf)
    return campo(" ".join(x["texto"] for x in valores), valores, etiqueta, metodo)


def _grupos_etiquetas(items, etiquetas):
    encontrados = []
    for it in items:
        if any(normalizar(etq) in it["norm"] for etq in etiquetas):
            encontrados.append(it)
    encontrados.sort(key=lambda z: z["cy"])
    grupos = []
    for it in encontrados:
        grupo = next((g for g in grupos if abs(g["cy"] - it["cy"]) <= 35), None)
        if grupo is None:
            grupos.append({"cy": it["cy"], "items": [it]})
        else:
            grupo["items"].append(it)
            grupo["cy"] = median(x["cy"] for x in grupo["items"])
    return sorted(grupos, key=lambda g: g["cy"])


def _extraer_columnas(items, grupo, etiquetas, min_conf=0.55, direccion="arriba"):
    """Lee valores alineados con encabezados por columnas X."""
    anclas = []
    for etiqueta in etiquetas:
        a = next((it for it in grupo["items"] if normalizar(etiqueta) in it["norm"]), None)
        anclas.append(a)
    centros = [a["cx"] if a else None for a in anclas]
    validos = [x for x in centros if x is not None]
    if not validos:
        return [campo("", [], e, "ocria_geometria_formato_nuevo") for e in etiquetas]
    limites = []
    for i, cx in enumerate(centros):
        if cx is None:
            limites.append((None, None)); continue
        previos = [x for x in centros[:i] if x is not None]
        siguientes = [x for x in centros[i+1:] if x is not None]
        izq = (max(previos) + cx) / 2 if previos else -1e9
        der = (cx + min(siguientes)) / 2 if siguientes else 1e9
        limites.append((izq, der))
    resultados = []
    for etiqueta, ancla, (izq, der) in zip(etiquetas, anclas, limites):
        if not ancla:
            resultados.append(campo("", [], etiqueta, "ocria_geometria_formato_nuevo")); continue
        factor = float(DPI) / 72.0
        if direccion == "abajo":
            dentro = lambda it: grupo["cy"] + 2 * factor < it["cy"] <= grupo["cy"] + 38 * factor
        else:
            dentro = lambda it: grupo["cy"] - 38 * factor <= it["cy"] < grupo["cy"] - 2 * factor
        candidatos = [it for it in items
            if (it["cx"] >= izq and it["cx"] < der)
            and dentro(it)
            and float(it.get("confianza") or 0) >= min_conf
            and it not in grupo["items"]]
        if candidatos:
            # Tomar solo la línea de valores más próxima a los encabezados.
            y_obj = (min if direccion == "abajo" else max)(it["cy"] for it in candidatos)
            candidatos = [it for it in candidatos if abs(it["cy"] - y_obj) <= 8 * factor]
        candidatos.sort(key=lambda z: z["cx"])
        resultados.append(campo(" ".join(it["texto"] for it in candidatos), candidatos,
                                 etiqueta, "ocria_geometria_formato_nuevo"))
    return resultados


def detectar_formato_nuevo(page):
    textos = " ".join(normalizar(x.get("text", "")) for x in page.get("text_items", []))
    marcadores = ("ENTIDAD DE REGISTRO", "MUNICIPIO DE REGISTRO",
                  "DATOS DE LA PERSONA REGISTRADA", "PRIMER APELLIDO")
    return sum(m in textos for m in marcadores) >= 3


def extraer_formato_nuevo(page, dpi=DPI):
    items = _items_geometricos(page, dpi=dpi)
    campos = {}

    # Encabezado e identificadores: valores debajo de cada etiqueta.
    anclas = {
        "folio": ["FOLIO"],
        "identificador_electronico": ["IDENTIFICADOR ELECTRONICO"],
        "curp": ["CLAVE UNICA DE REGISTRO DE POBLACION", "CLAVE ÚNICA DE REGISTRO DE POBLACIÓN"],
        "codigo_verificacion": [
            "CODIGO DE VERIFICACION",
            "CODIGO VERIFICACION",
        ],
        "entidad": ["ENTIDAD DE REGISTRO"],
        "municipio": ["MUNICIPIO DE REGISTRO"],
    }
    for key, labels in anclas.items():
        anchor = _buscar_item(items, labels)
        campos[key] = _campo_ancla(items, anchor, labels[0], "abajo", 30, 0.55)

    etiquetas_registro = ["OFICIALIA", "FECHA DE REGISTRO", "LIBRO", "NUMERO DE ACTA"]
    grupos_reg = _grupos_etiquetas(items, etiquetas_registro)
    grupo_reg = next((g for g in grupos_reg if len(g["items"]) >= 3), None)
    claves_reg = ["oficialia", "fecha_registro", "libro", "numero_acta"]
    if grupo_reg:
        for key, dato in zip(claves_reg, _extraer_columnas(items, grupo_reg, etiquetas_registro, direccion="abajo")):
            campos[key] = normalizar_campo_fecha(dato) if key == "fecha_registro" else dato
    else:
        for key, etq in zip(claves_reg, etiquetas_registro):
            campos[key] = campo("", [], etq, "ocria_geometria_formato_nuevo")

    # Persona registrada: tres columnas de nombre y tres de datos biográficos.
    etiquetas_nombre = ["NOMBRE(S)", "PRIMER APELLIDO", "SEGUNDO APELLIDO"]
    grupos_nombre = _grupos_etiquetas(items, etiquetas_nombre)
    grupo_persona = next((g for g in grupos_nombre if len(g["items"]) >= 3), None)
    if grupo_persona:
        valores = _extraer_columnas(items, grupo_persona, etiquetas_nombre)
    else:
        valores = [campo("", [], e, "ocria_geometria_formato_nuevo") for e in etiquetas_nombre]
    for key, dato in zip(["nombres", "primer_apellido", "segundo_apellido"], valores):
        campos[key] = dato
    # Campo compuesto que conserva el contrato histórico del frontend/lector.
    campos["nombre"] = campo(" ".join(campos[k]["valor"] for k in ["nombres", "primer_apellido", "segundo_apellido"] if campos[k].get("valor")),
                             [it for k in ["nombres", "primer_apellido", "segundo_apellido"] for it in []],
                             "NOMBRE COMPLETO", "ocria_geometria_formato_nuevo")
    # Reutilizar geometría y confianza de los tres componentes sin perder el original.
    partes = [campos[k] for k in ["nombres", "primer_apellido", "segundo_apellido"] if campos[k].get("valor")]
    if partes:
        campos["nombre"]["confianza"] = median(p["confianza"] for p in partes if p.get("confianza") is not None)
        cajas = [p.get("geometria_valor") for p in partes if p.get("geometria_valor")]
        if cajas:
            campos["nombre"]["geometria_valor"] = [min(c[0] for c in cajas), min(c[1] for c in cajas), max(c[2] for c in cajas), max(c[3] for c in cajas)]

    etiquetas_bio = ["SEXO", "FECHA DE NACIMIENTO", "LUGAR DE NACIMIENTO"]
    grupos_bio = _grupos_etiquetas(items, etiquetas_bio)
    grupo_bio = next((g for g in grupos_bio if len(g["items"]) >= 3), None)
    if grupo_bio:
        bio = _extraer_columnas(items, grupo_bio, etiquetas_bio)
    else:
        bio = [campo("", [], e, "ocria_geometria_formato_nuevo") for e in etiquetas_bio]
    for key, dato in zip(["sexo", "fecha_nacimiento", "lugar_nacimiento"], bio):
        campos[key] = normalizar_campo_fecha(dato) if key == "fecha_nacimiento" else dato

    # Filiación: filas repetidas de encabezados; cada fila anterior contiene un progenitor.
    etiquetas_filiacion = ["NOMBRE(S)", "PRIMER APELLIDO", "SEGUNDO APELLIDO", "NACIONALIDAD", "CURP"]
    grupos_filiacion = _grupos_etiquetas(items, etiquetas_filiacion)
    grupos_filiacion = [g for g in grupos_filiacion if len(g["items"]) >= 4]
    registros = []
    for idx, grupo in enumerate(grupos_filiacion[:2]):
        datos = _extraer_columnas(items, grupo, etiquetas_filiacion, min_conf=0.55)
        keys = ["nombre", "primer_apellido", "segundo_apellido", "nacionalidad", "curp"]
        campos_registro = {k: v for k, v in zip(keys, datos)}
        registros.append({"registro": idx + 1, "parentesco": "padre" if idx == 0 else "madre",
                          "campos": campos_registro, "estado": "requiere_confirmacion"})
    secciones = {"filiacion": {"estado": "candidatos_extraidos" if registros else "no_detectada",
                               "nota": "Formato nuevo: extracción por columnas y geometría; confirmar manualmente.",
                               "registros": registros}}

    for key, etiqueta in [("hora", "HORA"), ("presentado", "PRESENTADO"), ("comparecio", "COMPARECIO")]:
        campos.setdefault(key, campo("", [], etiqueta, "ocria_geometria_formato_nuevo"))
    resultado = {"campos": campos, "secciones": secciones,
                 "diagnostico": {"filas": len(preparar_filas(page, dpi)), "detecciones": len(items),
                                 "formato_detectado": "nuevo", "metodo_extraccion": "geometria_columnas"}}
    return aplicar_validaciones(resultado)


def extraer(page, dpi=DPI):
    filas = preparar_filas(page, dpi=dpi)
    campos = {}

    # Folio: valor en la fila inmediatamente inferior a la etiqueta.
    i, f = buscar_fila(filas, "FOLIO")
    if f and i + 1 < len(filas):
        v = " ".join(z["texto"] for z in filas[i + 1]["items"])
        campos["folio"] = campo(v, filas[i + 1]["items"], "FOLIO")
    else:
        campos["folio"] = campo("", [], "FOLIO")

    # Registro: etiquetas y valores en el mismo renglón.
    i, f = buscar_fila(filas, "OFICIALIA")
    if f:
        for key, label, stops in [
            ("oficialia", "OFICIALIA", ("NO. DE ACTA",)),
            ("numero_acta", "No. DE ACTA", ()),
        ]:
            v, its = extraer_valor_despues(f, label, stops)

            # No contaminar numero_acta con elementos posteriores a su etiqueta.
            if key == "numero_acta":
                x_etiqueta = next(
                    (
                        q["x"] for q in f["items"]
                        if "NO. DE ACTA" in q["norm"]
                    ),
                    10**9,
                )
                its = [z for z in f["items"] if z["x"] > x_etiqueta]
                v = " ".join(z["texto"] for z in its)

            campos[key] = campo(v, its, label)
    else:
        campos["oficialia"] = campo("", [], "OFICIALIA")
        campos["numero_acta"] = campo("", [], "No. DE ACTA")

    for key, label in [
        ("fecha_registro", "FECHA DE REGISTRO"),
        ("lugar_registro", "LUGAR DE REGISTRO"),
    ]:
        _, f = buscar_fila(filas, label)

        if f:
            v, its = extraer_valor_despues(f, label, ("CRIP", "CURP"))
            campos[key] = (
                normalizar_campo_fecha(campo(v, its, label))
                if key == "fecha_registro"
                else campo(v, its, label)
            )
        else:
            campos[key] = campo("", [], label)

    # Nombre completo en la fila posterior a NOMBRE.
    idx, f = buscar_fila(filas, "NOMBRE:", desde=0)
    if f:
        v, its = extraer_valor_despues(f, "NOMBRE:")
        campos["nombre"] = campo(v, its, "NOMBRE:")
    else:
        campos["nombre"] = campo("", [], "NOMBRE:")

    for key, label in [
        ("fecha_nacimiento", "FECHA DE NACIMIENTO"),
        ("lugar_nacimiento", "LUGAR DE NACIMIENTO"),
    ]:
        _, f = buscar_fila(filas, label)

        if f:
            v, its = extraer_valor_despues(f, label)
            campos[key] = (
                normalizar_campo_fecha(campo(v, its, label))
                if key == "fecha_nacimiento"
                else campo(v, its, label)
            )
        else:
            campos[key] = campo("", [], label)

    for key, label in [
        ("hora", "HORA"),
        ("presentado", "PRESENTADO"),
        ("sexo", "SEXO:"),
        ("comparecio", "COMPARECIO:"),
    ]:
        _, f = buscar_fila(filas, label)

        if f:
            v, its = extraer_valor_despues(
                f,
                label,
                ("PRESENTADO:", "SEXO:", "COMPARECIO:") if key == "hora" else (),
            )

            # Para cada campo, limitar el valor hasta la siguiente etiqueta.
            if key == "presentado":
                x_inicio = next(
                    (q["x"] for q in f["items"] if "PRESENTADO:" in q["norm"]),
                    10**9,
                )
                x_fin = next(
                    (q["x"] for q in f["items"] if "SEXO:" in q["norm"]),
                    10**9,
                )
                its = [z for z in f["items"] if x_inicio < z["x"] < x_fin]

            elif key == "sexo":
                x_inicio = next(
                    (q["x"] for q in f["items"] if "SEXO:" in q["norm"]),
                    10**9,
                )
                x_fin = next(
                    (q["x"] for q in f["items"] if "COMPARECIO:" in q["norm"]),
                    10**9,
                )
                its = [z for z in f["items"] if x_inicio < z["x"] < x_fin]

            elif key == "comparecio":
                x_inicio = next(
                    (q["x"] for q in f["items"] if "COMPARECIO:" in q["norm"]),
                    10**9,
                )
                its = [z for z in f["items"] if z["x"] > x_inicio]

            elif key == "hora":
                x_inicio = next(
                    (q["x"] for q in f["items"] if q["norm"] == "HORA"),
                    10**9,
                )
                x_fin = next(
                    (q["x"] for q in f["items"] if "PRESENTADO:" in q["norm"]),
                    10**9,
                )
                its = [z for z in f["items"] if x_inicio < z["x"] < x_fin]

            v = " ".join(z["texto"] for z in its)
            campos[key] = campo(v, its, label)
        else:
            campos[key] = campo("", [], label)

    # PADRES: los dos renglones NOMBRE separan padre y madre.
    padres = []
    nombre_rows = [
        (i, f)
        for i, f in enumerate(filas)
        if any(it["norm"] == "NOMBRE:" for it in f["items"])
    ]

    # El primer NOMBRE es la persona registrada; los dos siguientes son padre y madre.
    for pos, (ri, rf) in enumerate(nombre_rows[1:3], start=1):
        nv, ni = extraer_valor_despues(rf, "NOMBRE:")
        bloque = {"nombre": campo(nv, ni, "NOMBRE:")}

        # Buscar nacionalidad/edad entre este nombre y el siguiente progenitor.
        siguiente = (
            nombre_rows[pos + 1][0]
            if pos + 1 < len(nombre_rows[1:3])
            else len(filas)
        )

        for key, label in [
            ("nacionalidad", "NACIONALIDAD:"),
            ("edad", "EDAD:"),
        ]:
            _, ff = buscar_fila(filas, label, ri + 1)

            if ff is None or filas.index(ff) >= siguiente:
                bloque[key] = campo("", [], label)
                continue

            if key == "nacionalidad":
                vv, ii = extraer_valor_despues(ff, label, ("EDAD:",))
                x_inicio = next(
                    (
                        q["x"] for q in ff["items"]
                        if "NACIONALIDAD:" in q["norm"]
                    ),
                    10**9,
                )
                x_fin = next(
                    (q["x"] for q in ff["items"] if "EDAD:" in q["norm"]),
                    10**9,
                )
                ii = [z for z in ff["items"] if x_inicio < z["x"] < x_fin]
                vv = " ".join(z["texto"] for z in ii)
            else:
                x_inicio = next(
                    (q["x"] for q in ff["items"] if "EDAD:" in q["norm"]),
                    10**9,
                )
                ii = [z for z in ff["items"] if z["x"] > x_inicio]
                vv = " ".join(z["texto"] for z in ii)

            bloque[key] = campo(vv, ii, label)

        bloque["parentesco"] = "padre" if pos == 1 else "madre"
        padres.append(bloque)

    secciones = {
        "filiacion": {
            "estado": "candidatos_extraidos" if padres else "no_detectada",
            "nota": (
                "Formato antiguo: progenitores separados por bloques verticales; "
                "confirmar manualmente."
            ),
            "registros": [],
        }
    }

    for n, p in enumerate(padres, 1):
        secciones["filiacion"]["registros"].append({
            "registro": n,
            "parentesco": p["parentesco"],
            "campos": {
                k: v for k, v in p.items()
                if k != "parentesco"
            },
            "estado": "requiere_confirmacion",
        })

    resultado = {
        "campos": campos,
        "secciones": secciones,
        "diagnostico": {
            "filas": len(filas),
            "detecciones": sum(len(f["items"]) for f in filas),
        },
    }

    return aplicar_validaciones(resultado)



def adaptar_paginas_ocria(data, dpi=DPI):
    """Expone las detecciones OCRia en el contrato geométrico esperado por el frontend.

    OCRia entrega x/y/width/height en puntos PDF. El frontend existente consume
    coordenadas XYXY en píxeles, por lo que se convierten con dpi / 72.
    Se conservan también text_items, blocks y text originales como evidencia.
    """
    factor = float(dpi) / 72.0
    paginas = []

    for page in data.get("pages") or []:
        lineas = []
        for item in page.get("text_items") or []:
            texto = str(item.get("text") or "").strip()
            if not texto:
                continue

            try:
                x = float(item.get("x", 0))
                y = float(item.get("y", 0))
                w = float(item.get("width", 0))
                h = float(item.get("height", 0))
            except (TypeError, ValueError):
                continue

            linea = {
                "texto": texto,
                "coordenadas_xyxy": [
                    round(x * factor, 2),
                    round(y * factor, 2),
                    round((x + w) * factor, 2),
                    round((y + h) * factor, 2),
                ],
                "confianza": item.get("confidence"),
            }
            lineas.append(linea)

        paginas.append({
            "numero": page.get("page", len(paginas) + 1),
            "ancho": round(float(page.get("width", 0)) * factor, 2),
            "alto": round(float(page.get("height", 0)) * factor, 2),
            "ocr_lineas": lineas,
            "texto": page.get("text", ""),
            "text_items": page.get("text_items", []),
            "blocks": page.get("blocks", []),
        })

    return paginas


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("json_ocria")
    ap.add_argument(
        "-o",
        "--salida",
        default="resultado_adapter_ocria.json",
    )
    ap.add_argument(
        "--dpi",
        type=int,
        default=DPI,
        help="DPI usado al renderizar el PDF en LiteParse (predeterminado: 300)",
    )
    args = ap.parse_args()

    data = json.loads(Path(args.json_ocria).read_text(encoding="utf-8"))
    pages = data.get("pages") or []
    dpi = args.dpi if args.dpi > 0 else DPI

    if pages and detectar_formato_nuevo(pages[0]):
        result = extraer_formato_nuevo(pages[0], dpi=dpi)
    elif pages:
        result = extraer(pages[0], dpi=dpi)
        result["diagnostico"]["formato_detectado"] = "antiguo"
        result["diagnostico"]["metodo_extraccion"] = "geometria_filas"
    else:
        result = {"campos": {}, "secciones": {}, "diagnostico": {}}

    result["motor"] = "OCRia-nano-1"
    result["dpi"] = dpi
    result["paginas"] = adaptar_paginas_ocria(data, dpi=dpi)
    result["diagnostico"]["total_paginas"] = len(pages)
    result["diagnostico"]["paginas_con_geometria"] = len(result["paginas"])
    result["diagnostico"]["nota_extraccion"] = (
        "La extracción semántica de campos se ejecuta actualmente sobre la primera "
        "página; todas las páginas conservan sus detecciones y geometría OCRia."
        if len(pages) > 1 else
        "Extracción semántica y geometría disponibles para la página."
    )

    Path(args.salida).write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("Salida:", args.salida)
    print("Filas:", result["diagnostico"].get("filas"))
    print("Detecciones:", result["diagnostico"].get("detecciones"))
    print("Páginas:", result["diagnostico"].get("total_paginas"))
    print("Líneas geométricas:", sum(len(p["ocr_lineas"]) for p in result["paginas"]))

    for k, v in result["campos"].items():
        print(f"{k}: {v.get('valor')}")

    for registro in result["secciones"].get("filiacion", {}).get("registros", []):
        print(
            registro["parentesco"],
            {k: v.get("valor") for k, v in registro["campos"].items()},
        )


if __name__ == "__main__":
    main()
