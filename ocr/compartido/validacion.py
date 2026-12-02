"""Reglas compartidas de validación y consolidación V4/V19.
Extraídas literalmente de lector_paddleocr_v4_1.py; no cambian sus reglas.
"""
import re
from datetime import datetime


PATRONES_V19 = {
    "folio": re.compile(r"(?<!\d)\d{7,12}(?!\d)"),
    "curp": re.compile(r"\b[A-ZÑ]{4}\d{6}[HM][A-Z]{5}[A-Z0-9]\d\b", re.I),
    "identificador_electronico": re.compile(r"\b\d{15,22}\b"),
}


ALIASES_V19 = {
    "oficialia": ["oficialia", "numero de oficialia", "no de oficialia"],
    "fecha_registro": ["fecha de registro", "fecha registro"],
    "libro": ["libro", "numero de libro"],
    "numero_acta": ["numero de acta", "num de acta", "no de acta"],
    "nombre": ["nombre(s)", "nombres", "nombre"],
    "primer_apellido": ["primer apellido"],
    "segundo_apellido": ["segundo apellido"],
    "fecha_nacimiento": ["fecha de nacimiento"],
    "sexo": ["sexo"],
    "lugar_nacimiento": ["lugar de nacimiento"],
    "nacionalidad": ["nacionalidad"],
}


def normalizar_v19(texto):
    import unicodedata
    s = unicodedata.normalize("NFD", str(texto or ""))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", s.lower())).strip()


def validar_formato_v19(campo, valor):
    """Reglas no destructivas adaptadas de V19; nunca corrige el texto OCR."""
    if valor is None or not str(valor).strip():
        return False, "Sin valor reconocido"
    limpio = re.sub(r"\s+", "", str(valor))
    if campo in ("oficialia", "libro", "numero_acta"):
        limites = {"oficialia": 6, "libro": 8, "numero_acta": 10}
        ok = bool(re.fullmatch(rf"\d{{1,{limites[campo]}}}", limpio))
        return ok, "Número válido" if ok else "Formato numérico no válido"
    if campo == "folio":
        ok = bool(re.fullmatch(r"\d{7,12}", limpio))
        return ok, "Folio numérico" if ok else "Folio no válido"
    if campo in ("fecha_registro", "fecha_nacimiento"):
        if not re.fullmatch(r"\d{1,2}[/-]\d{1,2}[/-]\d{4}", limpio):
            return False, "Formato de fecha no válido"
        for fmt in ("%d/%m/%Y", "%d-%m-%Y"):
            try:
                datetime.strptime(limpio, fmt)
                return True, "Fecha calendario válida"
            except ValueError:
                pass
        return False, "Fecha inexistente"
    if campo == "curp":
        ok = bool(PATRONES_V19["curp"].fullmatch(limpio))
        return ok, "Estructura CURP válida" if ok else "Estructura CURP no válida"
    if campo == "identificador_electronico":
        ok = bool(re.fullmatch(r"\d{15,22}", limpio))
        return ok, "Identificador numérico admisible" if ok else "Longitud numérica no válida"
    if campo == "codigo_verificacion":
        ok = bool(re.fullmatch(r"\d{12,24}", limpio))
        return ok, "Código numérico admisible" if ok else "Longitud numérica no válida"
    if campo == "sexo":
        ok = normalizar_v19(valor) in ("hombre", "mujer", "masculino", "femenino")
        return ok, "Categoría admisible" if ok else "Texto no reconocido como sexo"
    if campo in ("nombre", "primer_apellido", "segundo_apellido", "lugar_nacimiento", "nacionalidad"):
        letras = re.sub(r"[^A-Za-zÁÉÍÓÚÜÑáéíóúüñ]", "", str(valor))
        ok = len(letras) >= 2 and len(str(valor).strip()) <= 100
        return ok, "Texto admisible" if ok else "Texto insuficiente"
    return False, "Campo sin regla de validación"


def dato_ausente(campo, detalle):
    return {
        "valor": None, "confianza": None, "metodo": "no_identificado",
        "formato_valido": False, "detalle_validacion": detalle,
        "validacion_humana": "pendiente", "estado": "captura_manual",
        "alternativas": [],
    }


def preparar_dato_v4(campo, dato):
    if not dato or dato.get("valor") in (None, ""):
        return dato_ausente(campo, "No se encontró una asociación OCR confiable")
    valor = str(dato.get("valor", "")).strip()
    ok, detalle = validar_formato_v19(campo, valor)
    salida = dict(dato)
    salida.update({
        "valor": valor,
        "formato_valido": ok,
        "detalle_validacion": detalle,
        "validacion_humana": "pendiente",
        "estado": "requiere_confirmacion" if ok else "captura_manual",
        "alternativas": salida.get("alternativas", []),
    })
    return salida


def consolidar_campos_v4(paginas):
    requeridos = [
        "oficialia", "fecha_registro", "libro", "numero_acta", "folio",
        "nombre", "primer_apellido", "segundo_apellido", "fecha_nacimiento",
        "sexo", "lugar_nacimiento", "nacionalidad", "curp",
        "identificador_electronico", "codigo_verificacion",
    ]
    campos = {}
    for campo in requeridos:
        elegido = None
        for pagina in paginas:
            candidato = pagina.get("campos_extraidos", {}).get(campo)
            if candidato and candidato.get("valor") not in (None, ""):
                elegido = candidato
                break
        campos[campo] = preparar_dato_v4(campo, elegido)

    # CURP y folio solo se toman de etiquetas/asociaciones explícitas.
    if campos["folio"]["valor"] is None:
        campos["folio"]["detalle_validacion"] = (
            "No se encontró una etiqueta FOLIO asociada a un valor; "
            "el identificador o número de certificado no se interpreta como folio"
        )
    if campos["nacionalidad"]["valor"] is None:
        campos["nacionalidad"]["detalle_validacion"] = (
            "No se infiere la nacionalidad de la persona registrada a partir de los datos de filiación"
        )

    cruzadas = []
    curp = (campos["curp"].get("valor") or "").upper()
    fecha_txt = campos["fecha_nacimiento"].get("valor") or ""
    sexo = normalizar_v19(campos["sexo"].get("valor") or "")
    if PATRONES_V19["curp"].fullmatch(curp):
        fecha_obj = None
        for fmt in ("%d/%m/%Y", "%d-%m-%Y"):
            try:
                fecha_obj = datetime.strptime(fecha_txt, fmt)
                break
            except ValueError:
                pass
        if fecha_obj:
            curp_fecha = curp[4:10]
            fecha_doc = fecha_obj.strftime("%y%m%d")
            cruzadas.append({
                "regla": "curp_fecha_nacimiento",
                "resultado": "coincide" if curp_fecha == fecha_doc else "discrepancia",
                "valor_documento": fecha_txt, "valor_curp": curp_fecha,
                "impacto": "informativo; requiere cotejo humano",
            })
        if sexo in ("hombre", "mujer", "masculino", "femenino"):
            sexo_curp = curp[10]
            sexo_doc = "H" if sexo in ("hombre", "masculino") else "M"
            cruzadas.append({
                "regla": "curp_sexo",
                "resultado": "coincide" if sexo_curp == sexo_doc else "discrepancia",
                "valor_documento": sexo, "valor_curp": sexo_curp,
                "impacto": "informativo; requiere cotejo humano",
            })

    recuperados = [k for k, v in campos.items() if v.get("valor") not in (None, "")]
    pendientes = [k for k, v in campos.items() if v.get("estado") == "captura_manual"]
    return campos, cruzadas, {
        "total_campos": len(campos), "campos_con_valor": len(recuperados),
        "campos_captura_manual": len(pendientes),
        "campos_recuperados": recuperados, "campos_pendientes": pendientes,
        "nota": "Validaciones informativas; no certifican legalmente el documento y no sustituyen revisión humana.",
    }


def validar_filiacion_v4(filiacion):
    """Valida campos de cada fila sin asignar parentesco ni completar ausencias."""
    for registro in filiacion.get("registros", []):
        for campo, dato in registro.get("campos", {}).items():
            if dato.get("valor") not in (None, ""):
                ok, detalle = validar_formato_v19(campo, dato["valor"])
                dato["formato_valido"] = ok
                dato["detalle_validacion"] = detalle
                dato["estado"] = "requiere_confirmacion" if ok else "captura_manual"
                dato["validacion_humana"] = "pendiente"
            else:
                dato.setdefault("formato_valido", False)
                dato.setdefault("detalle_validacion", "Campo ausente o no detectado; no se infiere")
                dato.setdefault("estado", "captura_manual")
    return filiacion
