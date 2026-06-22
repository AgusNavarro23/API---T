import fitz  # PyMuPDF
import re
from difflib import SequenceMatcher

try:
    import spacy
    nlp = spacy.load("es_core_news_sm")
except Exception:
    nlp = None


def extraer_texto_pdf(ruta_pdf):
    try:
        doc = fitz.open(ruta_pdf)
        texto_completo = ""
        for pagina in doc:
            texto_completo += pagina.get_text("text", sort=True) + "\n"
        return texto_completo
        print (texto_completo)
    except Exception:
        return ""


def fuzzy_match(descripcion, catalogo_aranceles, umbral=0.65):
    """
    Fuzzy Matching: compara la descripcion extraida del PDF con el catalogo
    de aranceles usando similitud de secuencias. Retorna el mejor match
    si supera el umbral de confianza.
    """
    desc_lower = descripcion.lower().strip()
    mejor_match = None
    mejor_score = 0.0

    for arancel in catalogo_aranceles:
        codigo = str(arancel.get("codigoRenta", "")).lower().strip()
        desc_bd = str(arancel.get("descripcion", "")).lower().strip()

        score_codigo = SequenceMatcher(None, desc_lower, codigo).ratio()
        score_desc = SequenceMatcher(None, desc_lower, desc_bd).ratio()

        # Tambien verificar si una contiene a la otra
        contiene = 1.0 if (codigo and codigo in desc_lower) or (desc_bd and desc_bd in desc_lower) else 0.0

        score = max(score_codigo, score_desc, contiene * 0.85)

        if score > mejor_score:
            mejor_score = score
            mejor_match = arancel

    if mejor_score >= umbral and mejor_match:
        return mejor_match, mejor_score
    return None, mejor_score


def analizar_dj(ruta_pdf, nombre_archivo):
    texto = extraer_texto_pdf(ruta_pdf)

    if not texto:
        return None

    lines = texto.split("\n")
    datos = {"archivo_origen": nombre_archivo, "texto_completo": texto}

    match_reg = re.search(r"COLEGIO DE ESCRIBANOS DE\s+(\d+)", texto)
    datos["nro_registro"] = int(match_reg.group(1)) if match_reg else 0

    match_cuit = re.search(r"\b(20|23|27|30|33)-\d{7,9}-\d\b", texto)
    datos["cuit_escribano"] = match_cuit.group(0) if match_cuit else "No encontrado"

    match_escritura = re.search(r"COLEGIO DE ESCRIBANOS DE\s+\d+\s+(\d+)\s*/\s*(\d+)", texto)
    if match_escritura:
        datos["nro_escritura"] = int(match_escritura.group(1))
        datos["codigo_dj"] = int(match_escritura.group(2))
    else:
        datos["nro_escritura"] = 0
        datos["codigo_dj"] = 0

    fechas = re.findall(r"(\d{2}/\d{2}/\d{4})", texto)
    datos["fecha_acto"] = fechas[1] if len(fechas) > 1 else "No encontrado"

    match_fecha_vto = re.search(
        r"Vencimiento.*?(\d{2}/\d{2}/\d{4})|Fecha de Vto\.?[\s:]+(\d{2}/\d{2}/\d{4})",
        texto,
        re.IGNORECASE,
    )
    if match_fecha_vto:
        datos["fecha_vto"] = match_fecha_vto.group(1) or match_fecha_vto.group(2)
    else:
        datos["fecha_vto"] = "No encontrado"

    # EXTRAER ARANCEL TIP
    match_tip = re.search(
        r"Hon\.? Fact\..*?Arancel TIP[\s\n]+([\d\.,]+)[\s\n]+([\d\.,]+)",
        texto,
        re.IGNORECASE,
    )

    if match_tip:
        datos["arancel_tip"] = float(match_tip.group(2).replace(",", ""))
    else:
        match_tip_fallback = re.search(r"Arancel TIP[\s\n]*([\d\.,]+)", texto, re.IGNORECASE)
        datos["arancel_tip"] = (
            float(match_tip_fallback.group(1).replace(",", ""))
            if match_tip_fallback
            else 0.0
        )

    resumen_actos = []
    for line in lines:
        match_inicio = re.search(r"^(\d{4})\s*-\s*(.*)", line.strip())
        if match_inicio:
            codigo = match_inicio.group(1)
            resto_linea = match_inicio.group(2)
            montos = re.findall(r"(\d+\.\d{2})", resto_linea)
            monto_final = montos[0] if montos else "0.00"
            desc_limpia = re.split(r"\d+\.\d{2}", resto_linea)[0].strip()
            resumen_actos.append({"codigo": codigo, "descripcion": desc_limpia, "monto": float(monto_final)})

    datos["actos_resumen"] = resumen_actos
    datos["actos_resumen_str"] = " ; ".join([f"{a['codigo']}|{a['descripcion']}|{a['monto']:.2f}" for a in resumen_actos])

    # EXTRACCION DE RUBROS
    matches_rubro_a = re.findall(
        r"([\d\.,]+)[\s]*Total Rubro \"A\"|Total Rubro \"A\"[^\d]*([\d\.,]+)",
        texto,
        re.IGNORECASE,
    )
    numeros_a = [m[0] or m[1] for m in matches_rubro_a if m[0] or m[1]]
    datos["rubro_a"] = float(numeros_a[-1].replace(",", "")) if numeros_a else 0.0

    match_rubro_b = re.search(r'Total Rubro "B"[^\d]*([\d\.,]+)', texto)
    datos["rubro_b"] = (
        float(match_rubro_b.group(1).replace(",", "")) if match_rubro_b else 0.0
    )

    match_rubro_c = re.search(r'Rubro "C"[^\d]*([\d\.,]+)', texto)
    datos["rubro_c"] = (
        float(match_rubro_c.group(1).replace(",", "")) if match_rubro_c else 0.0
    )

    match_rubro_d = re.search(r'Rubro "D"[^\d]*([\d\.,]+)', texto)
    datos["rubro_d"] = (
        float(match_rubro_d.group(1).replace(",", "")) if match_rubro_d else 0.0
    )

    # Total General
    match_total = re.search(r"Total General a Depositar\s*([\d\.,]+)", texto)
    datos["total_general"] = (
        float(match_total.group(1).replace(",", "")) if match_total else 0.0
    )

    # PLN: Extraer observaciones del texto libre usando NER
    if nlp:
        doc = nlp(texto[:5000])
        observaciones = []
        for ent in doc.ents:
            if ent.label_ in ("ORG", "LOC", "PRODUCT"):
                observaciones.append(f"{ent.text} ({ent.label_})")
        datos["observaciones_nlp"] = " | ".join(observaciones) if observaciones else ""
    else:
        datos["observaciones_nlp"] = ""

    return datos
