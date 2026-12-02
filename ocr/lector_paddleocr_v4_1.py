# -*- coding: utf-8 -*-
"""
Lector experimental PaddleOCR V4 - PaddleOCR + reglas semánticas/validación de V19.
No modifica lector_inteligente_v19.py ni versiones anteriores.

V4:
- Una pasada OCR general por página.
- Conserva las cajas originales de PaddleOCR (nivel línea).
- Convierte coordenadas a x/y/w/h sin inventar cajas por palabra.
- Clasifica de forma orientativa los dos formatos de acta de nacimiento.
- Genera JSON, TXT e imagen de evidencia.
- No ejecuta Tesseract.
"""
import argparse
import csv
import json
import re
from datetime import datetime
from pathlib import Path
from statistics import median

import truststore
truststore.inject_into_ssl()

import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageOps, ImageEnhance
from paddleocr import PaddleOCR

# Lógica compartida: extracción semántica y validación, independiente del motor OCR.
from compartido.extraccion import (
    normalizar_texto,
    clasificar_formato,
    agrupar_lineas_geometricas,
    extraer_candidatos,
    centro,
    buscar_linea,
    limpiar_etiqueta,
    valor_encima_de_etiqueta,
    extraer_campo_por_etiqueta,
    valor_debajo_de_etiqueta,
    extraer_datos_registrales,
    valor_multilinea_encima_de_etiqueta,
    extraer_persona_registrada,
    extraer_filiacion,
    extraer_identificadores,
    extraer_semantica_pagina,
)
from compartido.validacion import (
    validar_formato_v19,
    dato_ausente,
    preparar_dato_v4,
    consolidar_campos_v4,
    validar_filiacion_v4,
)

BASE = Path(__file__).resolve().parent.parent
PDF_DEFAULT = BASE / "storage" / "originales" / "acta_prueba elsa.pdf"
DPI_DEFAULT = 300
OCR_LIMIT_DEFAULT = 1920




def a_lista(valor):
    if hasattr(valor, "tolist"):
        return valor.tolist()
    return valor


def normalizar_resultado_paddle(resultado, pagina_num):
    """Normaliza salida PP-OCRv5 sin convertir cajas de línea en palabras."""
    datos = resultado.json
    if "res" in datos:
        datos = datos["res"]

    textos = datos.get("rec_texts", []) or []
    scores = datos.get("rec_scores", []) or []
    cajas = datos.get("rec_boxes", []) or []

    lineas = []
    for i, texto in enumerate(textos):
        texto = str(texto).strip()
        if not texto:
            continue

        score = float(scores[i]) if i < len(scores) else None
        caja = a_lista(cajas[i]) if i < len(cajas) else None

        x1 = y1 = x2 = y2 = None
        if isinstance(caja, (list, tuple)) and len(caja) >= 4:
            x1, y1, x2, y2 = [int(round(float(v))) for v in caja[:4]]

        lineas.append({
            "texto": texto,
            "confianza": score,  # PaddleOCR devuelve normalmente 0..1
            "coordenadas_xyxy": [x1, y1, x2, y2] if x1 is not None else None,
            "x": x1,
            "y": y1,
            "w": max(0, x2 - x1) if x1 is not None else None,
            "h": max(0, y2 - y1) if y1 is not None else None,
            "pagina": pagina_num,
            "unidad_geometrica": "linea",
            "motor": "PaddleOCR PP-OCRv5",
        })
    return lineas


def ejecutar_ocr(ocr, imagen, limite):
    resultados = ocr.predict(
        input=str(imagen),
        text_det_limit_side_len=limite,
        text_det_limit_type="max",
    )
    if not resultados:
        return []
    return normalizar_resultado_paddle(resultados[0], pagina_num=1)


































def caja_sospechosa(caja):
    """Detecta cajas OCR demasiado altas para un campo de texto de una línea."""
    if not caja or len(caja) != 4 or any(v is None for v in caja):
        return True
    x1, y1, x2, y2 = caja
    ancho = max(1, x2 - x1)
    alto = max(1, y2 - y1)
    return alto > 75 or alto / ancho > 0.32


def segunda_lectura_campo(ocr, imagen_path, dato, campo, etiqueta, limite, carpeta_salida):
    """
    Relee una región estrecha situada encima de la etiqueta.
    La segunda lectura se guarda como evidencia y nunca elimina el OCR original.
    """
    if not dato or not etiqueta or etiqueta.get("x") is None:
        return None

    # La región se calcula desde la etiqueta, no desde la caja sospechosa.
    # Así se evita incluir gran parte de la marca de agua o columnas vecinas.
    x1 = max(0, int(etiqueta["x"] - 28))
    x2 = int(etiqueta["x"] + etiqueta["w"] + 28)
    y2 = max(1, int(etiqueta["y"] - 2))
    y1 = max(0, y2 - 145)

    with Image.open(imagen_path) as original:
        original = original.convert("RGB")
        x2 = min(original.width, x2)
        y2 = min(original.height, y2)
        if x2 <= x1 or y2 <= y1:
            return None

        recorte = original.crop((x1, y1, x2, y2))
        # Aumenta legibilidad sin alterar la imagen original almacenada.
        gris = ImageOps.grayscale(recorte)
        gris = ImageOps.autocontrast(gris, cutoff=1)
        gris = ImageEnhance.Contrast(gris).enhance(1.25)
        ampliada = gris.resize((gris.width * 2, gris.height * 2), Image.Resampling.LANCZOS)
        ruta_recorte = Path(carpeta_salida) / f"segunda_lectura_{campo}.png"
        ampliada.save(ruta_recorte)

    resultados = ocr.predict(
        input=str(ruta_recorte),
        text_det_limit_side_len=limite,
        text_det_limit_type="max",
    )
    if not resultados:
        return {
            "estado": "sin_resultado",
            "archivo_evidencia": ruta_recorte.name,
            "candidatos": [],
        }

    detecciones = normalizar_resultado_paddle(resultados[0], pagina_num=1)
    candidatos = []
    for item in detecciones:
        texto = item["texto"].strip()
        caja = item.get("coordenadas_xyxy")
        if not texto or not caja or any(v is None for v in caja):
            continue

        # Coordenadas del recorte (ampliado 2x) a coordenadas de la página.
        cx1, cy1, cx2, cy2 = caja
        caja_pagina = [
            int(round(cx1 / 2 + x1)),
            int(round(cy1 / 2 + y1)),
            int(round(cx2 / 2 + x1)),
            int(round(cy2 / 2 + y1)),
        ]
        alto = caja_pagina[3] - caja_pagina[1]
        if alto > 75:
            continue
        if limpiar_etiqueta(texto) in {
            "NOMBRE(S)", "NOMBRES", "PRIMER APELLIDO", "SEGUNDO APELLIDO",
            "SEXO", "FECHA DE NACIMIENTO", "LUGAR DE NACIMIENTO"
        }:
            continue

        candidatos.append({
            "valor": texto,
            "confianza": item["confianza"],
            "coordenadas_xyxy": caja_pagina,
        })

    candidatos.sort(
        key=lambda z: (z["confianza"] if z["confianza"] is not None else 0),
        reverse=True
    )

    original = {
        "valor": dato.get("valor"),
        "confianza": dato.get("confianza"),
        "geometria": dato.get("geometria_valor"),
    }
    elegido = candidatos[0] if candidatos else None

    resultado = {
        "estado": "candidato_segunda_lectura" if elegido else "sin_candidato_valido",
        "campo": campo,
        "original": original,
        "candidatos": candidatos,
        "archivo_evidencia": ruta_recorte.name,
        "requiere_confirmacion": True,
    }

    # Solo propone sustitución cuando la lectura nueva tiene confianza
    # claramente superior; nunca la confirma automáticamente.
    conf_original = dato.get("confianza") or 0
    if elegido and (elegido["confianza"] or 0) >= conf_original + 0.015:
        resultado["valor_propuesto"] = elegido["valor"]
        resultado["confianza_propuesta"] = elegido["confianza"]
    return resultado


def refinar_campos_persona(ocr, imagen_path, lineas, campos, limite, carpeta_salida):
    """Aplica segunda lectura únicamente a nombres/apellidos con cajas sospechosas."""
    if not campos:
        return {}

    h_persona = buscar_linea(lineas, ["DATOS DE LA PERSONA REGISTRADA"])
    h_filiacion = buscar_linea(lineas, ["DATOS DE FILIACION DE LA PERSONA REGISTRADA"])
    if not h_persona:
        return {}

    y0 = h_persona["y"] + h_persona["h"]
    y1 = h_filiacion["y"] if h_filiacion else None
    aliases = {
        "nombre": ["NOMBRE(S)", "NOMBRES"],
        "primer_apellido": ["PRIMER APELLIDO"],
        "segundo_apellido": ["SEGUNDO APELLIDO"],
    }
    resultados = {}

    for campo, alias in aliases.items():
        dato = campos.get(campo)
        if not dato or not caja_sospechosa(dato.get("geometria_valor")):
            continue
        etiqueta = buscar_linea(lineas, alias, y0, y1)
        if not etiqueta:
            continue
        segunda = segunda_lectura_campo(
            ocr, imagen_path, dato, campo, etiqueta, limite, carpeta_salida
        )
        if segunda:
            resultados[campo] = segunda
            if segunda.get("valor_propuesto"):
                # Mantiene el valor original para auditoría y expone la propuesta aparte.
                dato["valor_original"] = dato["valor"]
                dato["valor"] = segunda["valor_propuesto"]
                dato["confianza_original"] = dato.get("confianza")
                dato["confianza"] = segunda["confianza_propuesta"]
                dato["metodo"] = "segunda_lectura_selectiva_v4"
                dato["validacion_humana"] = "pendiente"
                dato["segunda_lectura"] = segunda
    return resultados





# ---------------- V4: REGLAS SEMÁNTICAS Y VALIDACIÓN PORTADAS DE V19 ----------------















def procesar(pdf_path, dpi, limite, output_root=None):
    pdf_path = Path(pdf_path).resolve()
    if not pdf_path.is_file():
        raise FileNotFoundError(f"No existe el PDF: {pdf_path}")

    raiz_salida = Path(output_root).resolve() if output_root else (
        BASE / "storage" / "paddleocr" / f"{pdf_path.stem}_v4_1"
    )
    raiz_salida.mkdir(parents=True, exist_ok=True)

    documento = pdfium.PdfDocument(str(pdf_path))
    print(f"Documento: {pdf_path.name}")
    print(f"Páginas: {len(documento)}")
    print("Inicializando PaddleOCR PP-OCRv5...")

    ocr = PaddleOCR(
        lang="es",
        ocr_version="PP-OCRv5",
        text_det_limit_side_len=limite,
        text_det_limit_type="max",
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
    )

    paginas = []
    for indice in range(len(documento)):
        numero = indice + 1
        imagen = documento[indice].render(scale=dpi / 72).to_pil().convert("RGB")
        imagen_path = raiz_salida / f"pagina_{numero:03d}.png"
        imagen.save(imagen_path)

        print(f"Procesando página {numero}...")
        resultados = ocr.predict(
            input=str(imagen_path),
            text_det_limit_side_len=limite,
            text_det_limit_type="max",
        )
        lineas = normalizar_resultado_paddle(resultados[0], numero) if resultados else []
        for linea in lineas:
            linea["pagina"] = numero

        renglones = agrupar_lineas_geometricas(lineas)
        formato = clasificar_formato(lineas)
        candidatos = extraer_candidatos(lineas)
        campos_semanticos = extraer_semantica_pagina(lineas)
        campos_semanticos["filiacion"] = validar_filiacion_v4(campos_semanticos.get("filiacion", {}))
        segunda_lectura = refinar_campos_persona(
            ocr,
            imagen_path,
            lineas,
            campos_semanticos,
            limite,
            raiz_salida,
        )

        evidencia = imagen.copy()
        dibujo = ImageDraw.Draw(evidencia)
        for linea in lineas:
            caja = linea.get("coordenadas_xyxy")
            if caja and None not in caja:
                x1, y1, x2, y2 = caja
                dibujo.rectangle((x1, y1, x2, y2), outline="red", width=2)
        evidencia_path = raiz_salida / f"pagina_{numero:03d}_evidencia.png"
        evidencia.save(evidencia_path)

        paginas.append({
            "pagina": numero,
            "imagen": imagen_path.name,
            "evidencia": evidencia_path.name,
            "ancho": imagen.width,
            "alto": imagen.height,
            "formato": formato,
            "total_detecciones": len(lineas),
            "total_renglones_geometricos": len(renglones),
            "ocr_lineas": lineas,
            "renglones_geometricos": renglones,
            "candidatos_patron": candidatos,
            "campos_extraidos": campos_semanticos,
            "segunda_lectura_selectiva": segunda_lectura,
        })
        print(f"  Detecciones: {len(lineas)} | renglones: {len(renglones)}")
        print(f"  Formato estimado: {formato['tipo_estimado']}")

    documento.close()

    campos_finales, validaciones_cruzadas, control_calidad = consolidar_campos_v4(paginas)
    filiacion_global = next((p.get("campos_extraidos", {}).get("filiacion") for p in paginas
                             if p.get("campos_extraidos", {}).get("filiacion", {}).get("registros")),
                            {"estado": "sin_datos_suficientes", "registros": []})
    salida = {
        "lector": "lector_paddleocr_v4_1",
        "version_motor": "4.1-experimental",
        "estado": "experimental_no_produccion",
        "motor": "PaddleOCR",
        "modelo": "PP-OCRv5",
        "idioma": "es",
        "dpi": dpi,
        "limite_deteccion": limite,
        "estrategia": [
            "PaddleOCR_PP-OCRv5_como_motor_principal",
            "extraccion_geometrica_y_semantica_derivada_de_V3_3",
            "reglas_de_validacion_y_control_de_calidad_portadas_de_V19",
            "segunda_lectura_selectiva_de_campos_con_cajas_sospechosas",
            "lectura_multilinea_de_lugar_nacimiento_en_misma_columna",
            "sin_Tesseract_ni_autocorreccion_automatica",
            "revision_humana_obligatoria",
        ],
        "archivo_original": pdf_path.name,
        "campos": campos_finales,
        "secciones": {
            "persona_registrada": ["nombre", "primer_apellido", "segundo_apellido", "fecha_nacimiento", "sexo", "lugar_nacimiento", "nacionalidad"],
            "datos_registrales": ["oficialia", "fecha_registro", "libro", "numero_acta", "folio"],
            "identificadores": ["curp", "identificador_electronico", "codigo_verificacion"],
            "filiacion": filiacion_global,
        },
        "validaciones_cruzadas": validaciones_cruzadas,
        "control_calidad": control_calidad,
        "paginas": paginas,
        "nota": (
            "V4 integra reglas de validación y control de calidad de V19 con OCR PaddleOCR. "
            "No incorpora las funciones de reconocimiento Tesseract de V19. "
            "Todos los datos requieren cotejo humano y esta versión no es de producción."
        ),
    }

    json_path = raiz_salida / "resultado_paddleocr_v4_1.json"
    txt_path = raiz_salida / "resultado_paddleocr_v4_1.txt"
    csv_path = raiz_salida / "reporte_revision_humana_v4_1.csv"
    with json_path.open("w", encoding="utf-8") as f:
        json.dump(salida, f, ensure_ascii=False, indent=2)

    with txt_path.open("w", encoding="utf-8") as f:
        for pagina in paginas:
            f.write(f"\n===== PÁGINA {pagina['pagina']} =====\n")
            f.write(f"FORMATO: {pagina['formato']['tipo_estimado']}\n")
            f.write("\n--- OCR GENERAL ---\n")
            for linea in pagina["ocr_lineas"]:
                f.write(
                    f"{linea['texto']} "
                    f"[conf={linea['confianza']}] "
                    f"[caja={linea['coordenadas_xyxy']}]\n"
                )
            f.write("\n--- CAMPOS EXTRAÍDOS ---\n")
            f.write(json.dumps(pagina["campos_extraidos"], ensure_ascii=False, indent=2))
            f.write("\n\n--- CANDIDATOS DE PATRÓN ---\n")
            for candidato in pagina["candidatos_patron"]:
                f.write(
                    f"{candidato['tipo']}: {candidato['valor']} "
                    f"[conf={candidato['confianza_ocr']}]\n"
                )

    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "seccion", "campo", "valor_ocr", "confianza_ocr", "formato_valido",
            "detalle_validacion", "estado_ocr", "valor_confirmado_por_revisor", "observaciones"
        ])
        writer.writeheader()
        grupos = {
            "persona_registrada": ["nombre", "primer_apellido", "segundo_apellido", "fecha_nacimiento", "sexo", "lugar_nacimiento", "nacionalidad"],
            "datos_registrales": ["oficialia", "fecha_registro", "libro", "numero_acta", "folio"],
            "identificadores": ["curp", "identificador_electronico", "codigo_verificacion"],
        }
        for seccion, nombres in grupos.items():
            for campo in nombres:
                d = campos_finales[campo]
                writer.writerow({
                    "seccion": seccion, "campo": campo, "valor_ocr": d.get("valor") or "",
                    "confianza_ocr": d.get("confianza", ""), "formato_valido": d.get("formato_valido", False),
                    "detalle_validacion": d.get("detalle_validacion", ""), "estado_ocr": d.get("estado", ""),
                    "valor_confirmado_por_revisor": "", "observaciones": "",
                })
        for registro in filiacion_global.get("registros", []):
            for campo, d in registro.get("campos", {}).items():
                writer.writerow({
                    "seccion": f"filiacion_fila_{registro.get('registro')}", "campo": campo,
                    "valor_ocr": d.get("valor") or "", "confianza_ocr": d.get("confianza", ""),
                    "formato_valido": d.get("formato_valido", False), "detalle_validacion": d.get("detalle_validacion", ""),
                    "estado_ocr": d.get("estado", ""), "valor_confirmado_por_revisor": "", "observaciones": "",
                })

    print("\nPADDLEOCR V4 FINALIZADO — EXPERIMENTAL")
    for campo, dato in campos_finales.items():
        print(f"{campo}: {dato.get('valor') or 'NO IDENTIFICADO'} | válido={dato.get('formato_valido')} | estado={dato.get('estado')}")
    print(f"JSON: {json_path}")
    print(f"TXT:  {txt_path}")
    print(f"CSV:  {csv_path}")
    print(f"Salida: {raiz_salida}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Lector experimental PaddleOCR V4 para actas de nacimiento."
    )
    parser.add_argument("pdf", nargs="?", default=str(PDF_DEFAULT))
    parser.add_argument("--dpi", type=int, default=DPI_DEFAULT)
    parser.add_argument("--limite", type=int, default=OCR_LIMIT_DEFAULT)
    parser.add_argument("--salida", default=None)
    args = parser.parse_args()
    procesar(args.pdf, args.dpi, args.limite, args.salida)
