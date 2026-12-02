"""Funciones compartidas de normalización, geometría y extracción semántica.
Extraídas literalmente de lector_paddleocr_v4_1.py; no cambian sus reglas.
"""
import re
from statistics import median


def normalizar_texto(texto):
    texto = str(texto or "").upper()
    texto = texto.replace("Á", "A").replace("É", "E").replace("Í", "I")
    texto = texto.replace("Ó", "O").replace("Ú", "U").replace("Ü", "U")
    return re.sub(r"\s+", " ", texto).strip()


def clasificar_formato(lineas):
    """Clasificación heurística; no decide la validez del documento."""
    textos = [normalizar_texto(x["texto"]) for x in lineas]
    conjunto = " | ".join(textos)

    marcadores_moderno = [
        "SOY MEXICO", "DIRECTOR GENERAL DEL REGISTRO",
        "IDENTIFICADOR ELECTRONICO", "CODIGO DE VERIFICACION",
    ]
    marcadores_antiguo = [
        "FOLIO", "ENC. DE DPCHO.", "DIRECCION GENERAL DEL REGISTRO CIVIL",
    ]

    puntos_moderno = sum(m in conjunto for m in marcadores_moderno)
    puntos_antiguo = sum(m in conjunto for m in marcadores_antiguo)

    if puntos_antiguo > puntos_moderno:
        tipo = "acta_nacimiento_formato_antiguo"
    elif puntos_moderno > puntos_antiguo:
        tipo = "acta_nacimiento_formato_moderno"
    else:
        tipo = "acta_nacimiento_formato_no_determinado"

    return {
        "tipo_estimado": tipo,
        "puntos_formato_moderno": puntos_moderno,
        "puntos_formato_antiguo": puntos_antiguo,
        "criterio": "Marcadores textuales; requiere validación en más documentos",
    }


def agrupar_lineas_geometricas(lineas):
    """Agrupa cajas de texto en renglones aproximados usando su geometría."""
    validas = [x for x in lineas if x.get("y") is not None and x.get("h") is not None]
    validas.sort(key=lambda z: (z["y"] + z["h"] / 2, z["x"] or 0))
    grupos = []

    for item in validas:
        centro_y = item["y"] + item["h"] / 2
        mejor = None
        mejor_dist = None

        for grupo in grupos[-10:]:
            centro_grupo = median([z["y"] + z["h"] / 2 for z in grupo])
            tolerancia = max(10, min(30, median([z["h"] for z in grupo + [item]]) * 0.75))
            distancia = abs(centro_y - centro_grupo)
            if distancia <= tolerancia and (mejor_dist is None or distancia < mejor_dist):
                mejor, mejor_dist = grupo, distancia

        if mejor is None:
            grupos.append([item])
        else:
            mejor.append(item)

    salida = []
    for grupo in grupos:
        grupo.sort(key=lambda z: z["x"] if z["x"] is not None else 0)
        salida.append({
            "texto": " ".join(z["texto"] for z in grupo),
            "confianza_promedio": sum(
                z["confianza"] for z in grupo if z["confianza"] is not None
            ) / max(1, sum(z["confianza"] is not None for z in grupo)),
            "coordenadas": {
                "x1": min(z["x"] for z in grupo),
                "y1": min(z["y"] for z in grupo),
                "x2": max(z["x"] + z["w"] for z in grupo),
                "y2": max(z["y"] + z["h"] for z in grupo),
            },
            "elementos": [z["texto"] for z in grupo],
        })
    return salida


def extraer_candidatos(lineas):
    """Extrae patrones inequívocos como candidatos, sin asignar campos por suposición."""
    candidatos = []
    patrones = {
        "curp": re.compile(r"\b[A-ZÑ]{4}\d{6}[HM][A-Z]{5}[A-Z0-9]\d\b", re.I),
        "fecha": re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{4}\b"),
        "identificador_numerico": re.compile(r"\b\d{18,22}\b"),
    }

    for linea in lineas:
        texto = linea["texto"]
        for tipo, patron in patrones.items():
            for match in patron.finditer(texto):
                candidatos.append({
                    "tipo": tipo,
                    "valor": match.group(0),
                    "texto_origen": texto,
                    "confianza_ocr": linea["confianza"],
                    "coordenadas_xyxy": linea["coordenadas_xyxy"],
                    "estado": "candidato_pendiente_de_asignacion_semantica",
                })
    return candidatos


def centro(caja):
    if not caja or len(caja) < 4 or any(v is None for v in caja):
        return None, None
    return (caja[0] + caja[2]) / 2, (caja[1] + caja[3]) / 2


def buscar_linea(lineas, expresiones, y_min=0, y_max=None):
    for linea in lineas:
        t = normalizar_texto(linea["texto"])
        y = linea.get("y") or 0
        if y < y_min or (y_max is not None and y > y_max):
            continue
        if any(e in t for e in expresiones):
            return linea
    return None


def limpiar_etiqueta(texto):
    """Normaliza etiquetas OCR para comparar aunque incluyan dos puntos o signos."""
    texto = normalizar_texto(texto)
    return re.sub(r"[^A-Z0-9Ñ() ]", "", texto).strip()


def valor_encima_de_etiqueta(
    lineas, etiqueta, campo, max_gap=115, tolerancia_x=170,
    excluir_cajas_altas=True
):
    """
    Busca una detección de texto encima de la etiqueta.
    Evita cajas anormalmente altas que suelen abarcar marca de agua o zonas vecinas.
    Conserva la caja OCR original; no inventa coordenadas por palabra.
    """
    if etiqueta is None or etiqueta.get("x") is None:
        return None

    ex = etiqueta["x"] + etiqueta["w"] / 2
    ey_top = etiqueta["y"]
    alto_etiqueta = max(1, etiqueta["h"])
    opciones = []
    etiquetas_genericas = (
        "NOMBRE", "PRIMER APELLIDO", "SEGUNDO APELLIDO", "SEXO",
        "FECHA DE NACIMIENTO", "LUGAR DE NACIMIENTO", "NACIONALIDAD", "CURP",
        "DATOS DE FILIACION", "DATOS DE LA PERSONA"
    )

    for c in lineas:
        if c is etiqueta or c.get("x") is None or c.get("w") is None:
            continue

        texto = normalizar_texto(c["texto"])
        texto_limpio = limpiar_etiqueta(texto)
        if any(e in texto_limpio for e in etiquetas_genericas):
            continue

        cx = c["x"] + c["w"] / 2
        gap = ey_top - (c["y"] + c["h"])
        if gap < -12 or gap > max_gap:
            continue

        # La alineación del centro ayuda, pero también aceptamos cajas anchas
        # cuando contienen el valor completo de una columna.
        distancia_x = abs(cx - ex)
        solapamiento = max(
            0,
            min(c["x"] + c["w"], etiqueta["x"] + etiqueta["w"])
            - max(c["x"], etiqueta["x"])
        )
        if distancia_x > tolerancia_x and solapamiento < min(c["w"], etiqueta["w"]) * 0.25:
            continue

        if excluir_cajas_altas and c.get("h") and c["h"] > max(65, alto_etiqueta * 3.0):
            continue
        if len(texto) < 2:
            continue

        # Penaliza cajas muy anchas que invaden columnas contiguas.
        penalizacion_ancho = max(0, c["w"] - max(260, etiqueta["w"] * 2.2)) * 0.12
        score = max(0, gap) + distancia_x * 0.30 + penalizacion_ancho
        opciones.append((score, c))

    if not opciones:
        return None

    opciones.sort(key=lambda z: z[0])
    elegido = opciones[0][1]
    return {
        "valor": elegido["texto"],
        "confianza": elegido["confianza"],
        "pagina": elegido["pagina"],
        "metodo": "deteccion_linea_encima_de_etiqueta_geometria_v32",
        "etiqueta_detectada": etiqueta["texto"],
        "estado": "requiere_confirmacion",
        "validacion_humana": "pendiente",
        "geometria_valor": elegido["coordenadas_xyxy"],
        "geometria_etiqueta": etiqueta["coordenadas_xyxy"],
    }


def extraer_campo_por_etiqueta(lineas, aliases, y_min=0, y_max=None, max_gap=115):
    etiqueta = buscar_linea(lineas, aliases, y_min, y_max)
    return valor_encima_de_etiqueta(lineas, etiqueta, aliases[0], max_gap=max_gap)


def valor_debajo_de_etiqueta(lineas, etiqueta, max_gap=110, tolerancia_x=280, patron=None):
    if etiqueta is None:
        return None
    ex = etiqueta["x"] + etiqueta["w"] / 2
    y_bottom = etiqueta["y"] + etiqueta["h"]
    opciones = []
    for c in lineas:
        if c is etiqueta or c.get("x") is None:
            continue
        gap = c["y"] - y_bottom
        cx = c["x"] + c["w"] / 2
        if gap < -8 or gap > max_gap or abs(cx-ex) > tolerancia_x:
            continue
        if patron and not re.search(patron, c["texto"]):
            continue
        opciones.append((gap + abs(cx-ex)*0.25, c))
    if not opciones:
        return None
    c = sorted(opciones, key=lambda z:z[0])[0][1]
    return {
        "valor": c["texto"], "confianza": c["confianza"], "pagina": c["pagina"],
        "metodo": "deteccion_linea_debajo_de_etiqueta",
        "etiqueta_detectada": etiqueta["texto"],
        "estado": "requiere_confirmacion", "validacion_humana": "pendiente",
        "geometria_valor": c["coordenadas_xyxy"],
        "geometria_etiqueta": etiqueta["coordenadas_xyxy"],
    }


def extraer_datos_registrales(lineas):
    """Asocia los valores de la fila inferior de la tabla con sus encabezados."""
    campos = {}
    etiquetas = {
        "oficialia": ["OFICIALIA"],
        "fecha_registro": ["FECHA DE REGISTRO"],
        "libro": ["LIBRO"],
        "numero_acta": ["NUMERO DE ACTA"],
    }
    halladas = {}
    for campo, aliases in etiquetas.items():
        halladas[campo] = buscar_linea(lineas, aliases)

    # Para cada encabezado, buscar el valor debajo, en la misma columna.
    for campo, etiqueta in halladas.items():
        if etiqueta is None:
            continue
        ex = etiqueta["x"] + etiqueta["w"] / 2
        y_bottom = etiqueta["y"] + etiqueta["h"]
        opciones = []
        for c in lineas:
            if c is etiqueta or c.get("x") is None:
                continue
            cy = c["y"] + c["h"] / 2
            gap = c["y"] - y_bottom
            if gap < -8 or gap > 100:
                continue
            cx = c["x"] + c["w"] / 2
            if abs(cx - ex) > max(70, etiqueta["w"] * 0.8):
                continue
            texto = c["texto"].strip()
            if campo == "fecha_registro" and not re.search(r"\d{1,2}[/-]\d{1,2}[/-]\d{4}", texto):
                continue
            if campo in ("oficialia", "libro", "numero_acta") and not re.search(r"\d", texto):
                continue
            opciones.append((gap + abs(cx-ex)*0.2, c))
        if opciones:
            elegido = sorted(opciones, key=lambda z: z[0])[0][1]
            campos[campo] = {
                "valor": elegido["texto"], "confianza": elegido["confianza"],
                "pagina": elegido["pagina"], "metodo": "tabla_registral_por_columna",
                "etiqueta_detectada": etiqueta["texto"],
                "estado": "requiere_confirmacion", "validacion_humana": "pendiente",
                "geometria_valor": elegido["coordenadas_xyxy"],
                "geometria_etiqueta": etiqueta["coordenadas_xyxy"],
            }

    # Folio: únicamente si aparece etiqueta explícita.
    etiqueta_folio = buscar_linea(lineas, ["FOLIO"])
    if etiqueta_folio:
        valor = valor_debajo_de_etiqueta(lineas, etiqueta_folio, max_gap=115, tolerancia_x=180, patron=r"\d{7,12}")
        if valor and re.fullmatch(r"\d{7,12}", re.sub(r"\D", "", valor["valor"])):
            valor["valor"] = re.sub(r"\D", "", valor["valor"])
            campos["folio"] = valor
    return campos


def valor_multilinea_encima_de_etiqueta(
    lineas, etiqueta, max_gap=150, tolerancia_x=210, max_lineas=3
):
    """
    Recupera valores de varias líneas apiladas en una misma columna.
    Se usa especialmente para Lugar de Nacimiento, que en algunos formatos
    contiene municipio y entidad en renglones separados.
    No incorpora texto lateral ni cajas excesivamente altas.
    """
    if etiqueta is None or etiqueta.get("x") is None:
        return None

    ex1 = etiqueta["x"]
    ex2 = etiqueta["x"] + etiqueta["w"]
    ey = etiqueta["y"]
    candidatos = []

    etiquetas_excluir = (
        "NOMBRE", "PRIMER APELLIDO", "SEGUNDO APELLIDO", "SEXO",
        "FECHA DE NACIMIENTO", "LUGAR DE NACIMIENTO", "NACIONALIDAD",
        "DATOS DE FILIACION", "DATOS DE LA PERSONA",
    )

    for c in lineas:
        if c is etiqueta or c.get("x") is None or c.get("w") is None:
            continue
        texto = normalizar_texto(c["texto"])
        if any(e in limpiar_etiqueta(texto) for e in etiquetas_excluir):
            continue
        gap = ey - (c["y"] + c["h"])
        if gap < -8 or gap > max_gap:
            continue
        if c.get("h", 0) > 65:
            continue

        cx = c["x"] + c["w"] / 2
        solapamiento = max(0, min(c["x"] + c["w"], ex2) - max(c["x"], ex1))
        if abs(cx - (ex1 + ex2) / 2) > tolerancia_x and solapamiento < min(c["w"], etiqueta["w"]) * 0.25:
            continue
        if len(texto) < 2:
            continue
        candidatos.append(c)

    if not candidatos:
        return None

    # Elegimos las líneas más próximas a la etiqueta y mantenemos su orden visual.
    candidatos.sort(key=lambda c: ey - (c["y"] + c["h"]))
    elegidos = candidatos[:max_lineas]
    elegidos.sort(key=lambda c: c["y"])

    valores = [c["texto"].strip() for c in elegidos]
    if len(valores) == 1:
        valor = valores[0]
    else:
        valor = ", ".join(valores)

    confianza = min(
        (c["confianza"] for c in elegidos if c.get("confianza") is not None),
        default=None,
    )
    return {
        "valor": valor,
        "confianza": confianza,
        "pagina": etiqueta.get("pagina"),
        "metodo": "deteccion_multilinea_misma_columna_v41",
        "etiqueta_detectada": etiqueta["texto"],
        "estado": "requiere_confirmacion",
        "validacion_humana": "pendiente",
        "geometria_valor": [
            min(c["x"] for c in elegidos),
            min(c["y"] for c in elegidos),
            max(c["x"] + c["w"] for c in elegidos),
            max(c["y"] + c["h"] for c in elegidos),
        ],
        "componentes_valor": [
            {
                "valor": c["texto"],
                "confianza": c["confianza"],
                "geometria": c["coordenadas_xyxy"],
            }
            for c in elegidos
        ],
        "geometria_etiqueta": etiqueta["coordenadas_xyxy"],
    }


def extraer_persona_registrada(lineas):
    h_persona = buscar_linea(lineas, ["DATOS DE LA PERSONA REGISTRADA"])
    h_filiacion = buscar_linea(lineas, ["DATOS DE FILIACION DE LA PERSONA REGISTRADA"])
    if not h_persona:
        return {}
    y0 = h_persona["y"] + h_persona["h"]
    y1 = h_filiacion["y"] if h_filiacion else None
    campos = {}
    aliases = {
        "nombre": ["NOMBRE(S)", "NOMBRES"],
        "primer_apellido": ["PRIMER APELLIDO"],
        "segundo_apellido": ["SEGUNDO APELLIDO"],
        "sexo": ["SEXO"],
        "fecha_nacimiento": ["FECHA DE NACIMIENTO"],
        "lugar_nacimiento": ["LUGAR DE NACIMIENTO"],
    }
    for campo, al in aliases.items():
        etiqueta = buscar_linea(lineas, al, y0, y1)
        if campo == "lugar_nacimiento":
            dato = valor_multilinea_encima_de_etiqueta(
                lineas, etiqueta, max_gap=150, tolerancia_x=210, max_lineas=3
            )
        else:
            dato = valor_encima_de_etiqueta(
                lineas, etiqueta, campo, max_gap=150, tolerancia_x=210
            )
        if dato:
            campos[campo] = dato
    return campos


def extraer_filiacion(lineas):
    """
    Extrae hasta dos filas de filiación.
    Agrupa etiquetas por renglón y limpia puntuación OCR (p. ej. 'Nombre(s):').
    No infiere parentesco ni transforma candidatos en datos confirmados.
    """
    h = buscar_linea(lineas, ["DATOS DE FILIACION DE LA PERSONA REGISTRADA"])
    if not h:
        return {"estado": "no_detectada", "registros": []}

    y0 = h["y"] + h["h"]
    h_fin = buscar_linea(lineas, ["ANOTACIONES MARGINALES", "CERTIFICACION"], y0)
    y1 = h_fin["y"] if h_fin else None
    bloque = [
        x for x in lineas
        if x.get("y") is not None and x.get("h") is not None
        and x["y"] >= y0 and (y1 is None or x["y"] < y1)
    ]

    mapa = {
        "NOMBRE(S)": "nombre",
        "NOMBRES": "nombre",
        "NOMBRE": "nombre",
        "PRIMER APELLIDO": "primer_apellido",
        "SEGUNDO APELLIDO": "segundo_apellido",
        "NACIONALIDAD": "nacionalidad",
        "CURP": "curp",
    }
    etiquetas = []
    for c in bloque:
        clave = limpiar_etiqueta(c["texto"])
        # Variantes frecuentes del OCR en las etiquetas.
        if clave in mapa and c.get("x") is not None:
            etiquetas.append((c, mapa[clave], c["y"] + c["h"] / 2))

    # Cada fila se forma con etiquetas que comparten aproximadamente la misma altura.
    filas = []
    for etiqueta, campo, cy in sorted(etiquetas, key=lambda z: z[2]):
        mejor = None
        mejor_dist = None
        for fila in filas:
            distancia = abs(fila["cy"] - cy)
            if distancia <= 42 and (mejor_dist is None or distancia < mejor_dist):
                mejor, mejor_dist = fila, distancia
        if mejor is None:
            filas.append({"cy": cy, "etiquetas": []})
            mejor = filas[-1]
        mejor["etiquetas"].append((etiqueta, campo))
        mejor["cy"] = median([e[0]["y"] + e[0]["h"] / 2 for e in mejor["etiquetas"]])

    filas.sort(key=lambda f: f["cy"])
    registros = []

    for idx, fila in enumerate(filas[:2], start=1):
        campos = {
            nombre: {
                "valor": None,
                "estado": "no_detectado",
                "validacion_humana": "pendiente",
            }
            for nombre in ("nombre", "primer_apellido", "segundo_apellido", "nacionalidad", "curp")
        }
        # Ordena por columna y limita la búsqueda a la fila correspondiente.
        for etiqueta, campo in sorted(fila["etiquetas"], key=lambda z: z[0]["x"]):
            dato = valor_encima_de_etiqueta(
                bloque,
                etiqueta,
                campo,
                max_gap=155,
                tolerancia_x=155,
                excluir_cajas_altas=True,
            )
            if dato and normalizar_texto(dato.get("valor")) not in {"-", "--", "---"}:
                campos[campo] = dato
            elif dato:
                campos[campo] = {
                    "valor": None,
                    "estado": "campo_vacio_o_guion",
                    "validacion_humana": "pendiente",
                    "geometria_valor": dato.get("geometria_valor"),
                    "geometria_etiqueta": dato.get("geometria_etiqueta"),
                }

        if any(v.get("valor") is not None for v in campos.values()):
            registros.append({
                "registro": idx,
                "parentesco": "no_determinado",
                "campos": campos,
                "estado": "requiere_confirmacion",
            })

    return {
        "estado": "candidatos_extraidos" if registros else "sin_datos_suficientes",
        "nota": (
            "Filas identificadas por la altura de sus etiquetas; "
            "parentesco no inferido. Todos los valores requieren confirmación humana."
        ),
        "registros": registros,
    }


def extraer_identificadores(lineas):
    salida = {}
    # CURP encabezado: valor cercano a etiqueta Clave Única.
    etiqueta = buscar_linea(lineas, ["CLAVE UNICA DE REGISTRO DE POBLACION"])
    if etiqueta:
        d = valor_debajo_de_etiqueta(lineas, etiqueta, max_gap=100, tolerancia_x=280, patron=r"[A-ZÑ]{4}\d{6}[HM][A-Z]{5}[A-Z0-9]\d")
        if d:
            salida["curp"] = d
    # Identificador electrónico: etiqueta y valor numérico próximo debajo.
    etiqueta = buscar_linea(lineas, ["IDENTIFICADOR ELECTRONICO"])
    if etiqueta:
        ex = etiqueta["x"] + etiqueta["w"]/2
        opciones = []
        for c in lineas:
            gap = c["y"] - (etiqueta["y"] + etiqueta["h"])
            cx = c["x"] + c["w"]/2
            limpio = re.sub(r"\D", "", c["texto"])
            if 0 <= gap <= 100 and abs(cx-ex) <= 250 and 18 <= len(limpio) <= 24:
                opciones.append((gap, c, limpio))
        if opciones:
            _, c, limpio = sorted(opciones, key=lambda z:z[0])[0]
            salida["identificador_electronico"] = {
                "valor": limpio, "confianza": c["confianza"], "pagina": c["pagina"],
                "metodo": "etiqueta_identificador_y_numero_inferior",
                "estado": "requiere_confirmacion", "validacion_humana": "pendiente",
                "geometria_valor": c["coordenadas_xyxy"],
                "geometria_etiqueta": etiqueta["coordenadas_xyxy"],
            }
    # Código de verificación: etiqueta inferior explícita.
    etiqueta = buscar_linea(lineas, ["CODIGO DE VERIFICACION"])
    if etiqueta:
        d = valor_debajo_de_etiqueta(lineas, etiqueta, max_gap=100, tolerancia_x=250, patron=r"\d{12,24}")
        if d:
            salida["codigo_verificacion"] = d
    return salida


def extraer_semantica_pagina(lineas):
    resultado = {}
    resultado.update(extraer_datos_registrales(lineas))
    resultado.update(extraer_persona_registrada(lineas))
    resultado["filiacion"] = extraer_filiacion(lineas)
    resultado.update(extraer_identificadores(lineas))
    return resultado
