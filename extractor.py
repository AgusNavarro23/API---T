import fitz  # PyMuPDF
import re
from difflib import SequenceMatcher

try:
    import spacy
    nlp = spacy.load("es_core_news_sm")
except Exception:
    nlp = None

try:
    from pln_processor import procesar_observaciones
except ImportError:
    procesar_observaciones = None


# ─────────────────────────────────────────────
# FUNCIONES ESPACIALES (Bounding Boxes)
# ─────────────────────────────────────────────

def get_spatial_lines(page):
    """Devuelve lista de {texto, x0, y0, x1, y1} ordenada por posicion."""
    items = []
    blocks = page.get_text("dict")["blocks"]
    for b in blocks:
        if b["type"] != 0:
            continue
        for line in b["lines"]:
            x0, y0, x1, y1 = line["bbox"]
            text = "".join(span["text"] for span in line["spans"]).strip()
            if text:
                items.append({"texto": text, "x0": x0, "y0": y0, "x1": x1, "y1": y1})
    items.sort(key=lambda i: (i["y0"], i["x0"]))
    return items


def _find_label(lines, texto_buscar):
    """Busca la linea que contenga texto_buscar, prefiriendo la mas corta (label vs. parrafo)."""
    buscar = texto_buscar.lower()
    matches = [l for l in lines if buscar in l["texto"].lower()]
    if not matches:
        return None
    # Preferir la mas corta (seguro es un label, no un parrafo que contiene la palabra)
    matches.sort(key=lambda l: len(l["texto"]))
    return matches[0]


def value_below(lines, label, max_y_dist=40, x_margin_extra=0):
    """Busca label y devuelve la linea inmediatamente debajo, dentro del mismo ancho horizontal.

    x_margin_extra: margen horizontal adicional (px) para campos anchos como Observaciones.
    """
    label_line = _find_label(lines, label)
    if not label_line:
        return None

    lbl_cx = (label_line["x0"] + label_line["x1"]) / 2
    lbl_w = label_line["x1"] - label_line["x0"]

    candidates = []
    for line in lines:
        if line is label_line:
            continue
        dy = line["y0"] - label_line["y1"]
        if dy < 0 or dy > max_y_dist:
            continue
        line_cx = (line["x0"] + line["x1"]) / 2
        x_dist = abs(line_cx - lbl_cx)
        if x_dist < lbl_w / 2 + 30 + x_margin_extra:
            candidates.append((dy, x_dist, line))

    if not candidates:
        return None
    candidates.sort(key=lambda c: (c[0], c[1]))  # primero el mas cercano en Y, luego en X
    return candidates[0][2]


def value_below_concat(lines, label, max_y_dist=40, x_margin_extra=0):
    """Como value_below pero concatena todos los textos en la misma fila Y."""
    label_line = _find_label(lines, label)
    if not label_line:
        return None

    lbl_cx = (label_line["x0"] + label_line["x1"]) / 2
    lbl_w = label_line["x1"] - label_line["x0"]

    candidates = []
    for line in lines:
        if line is label_line:
            continue
        dy = line["y0"] - label_line["y1"]
        if dy < 0 or dy > max_y_dist:
            continue
        line_cx = (line["x0"] + line["x1"]) / 2
        x_dist = abs(line_cx - lbl_cx)
        if x_dist < lbl_w / 2 + 30 + x_margin_extra:
            candidates.append((dy, line["y0"], line["x0"], line["texto"]))

    if not candidates:
        return None

    candidates.sort(key=lambda c: (c[0], c[1], c[2]))
    # Agrupar por dy (misma fila Y)
    first_dy = candidates[0][0]
    same_row = [c for c in candidates if abs(c[0] - first_dy) < 3]
    same_row.sort(key=lambda c: c[2])  # ordenar por X
    texto_completo = " ".join(c[3] for c in same_row).strip()
    return {"texto": texto_completo, "x0": same_row[0][2], "y0": same_row[0][1],
            "x1": same_row[-1][2], "y1": same_row[0][1]}


def value_right_of(lines, label, max_x_dist=150):
    """Busca label y devuelve la linea inmediatamente a la derecha, misma altura vertical."""
    label_line = _find_label(lines, label)
    if not label_line:
        return None

    lbl_cy = (label_line["y0"] + label_line["y1"]) / 2
    lbl_h = label_line["y1"] - label_line["y0"]

    candidates = []
    for line in lines:
        if line is label_line:
            continue
        dx = line["x0"] - label_line["x1"]
        if dx < 0 or dx > max_x_dist:
            continue
        line_cy = (line["y0"] + line["y1"]) / 2
        y_dist = abs(line_cy - lbl_cy)
        if y_dist < lbl_h / 2 + 10:
            candidates.append((dx, y_dist, line))

    if not candidates:
        return None
    candidates.sort(key=lambda c: (c[0], c[1]))
    return candidates[0][2]


# ─────────────────────────────────────────────
# EXTRACCION TRADICIONAL (regex)
# ─────────────────────────────────────────────

def extraer_texto_pdf_legacy(ruta_pdf):
    """Extraccion lineal legacy (get_text con sort)."""
    try:
        doc = fitz.open(ruta_pdf)
        texto_completo = ""
        for pagina in doc:
            texto_completo += pagina.get_text("text", sort=True) + "\n"
        doc.close()
        return texto_completo
    except Exception:
        return ""


def extraer_con_regex(texto, nombre_archivo):
    """Extraccion via regex sobre texto plano (original)."""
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
        texto, re.IGNORECASE,
    )
    if match_fecha_vto:
        datos["fecha_vto"] = match_fecha_vto.group(1) or match_fecha_vto.group(2)
    else:
        datos["fecha_vto"] = "No encontrado"

    match_tip = re.search(
        r"Hon\.? Fact\..*?Arancel TIP[\s\n]+([\d\.,]+)[\s\n]+([\d\.,]+)",
        texto, re.IGNORECASE,
    )
    if match_tip:
        datos["arancel_tip"] = float(match_tip.group(2).replace(",", ""))
    else:
        match_tip_fallback = re.search(r"Arancel TIP[\s\n]*([\d\.,]+)", texto, re.IGNORECASE)
        datos["arancel_tip"] = (
            float(match_tip_fallback.group(1).replace(",", ""))
            if match_tip_fallback else 0.0
        )

    resumen_actos = []
    for line_text in lines:
        match_inicio = re.search(r"^(\d{4})\s*-\s*(.*)", line_text.strip())
        if match_inicio:
            codigo = match_inicio.group(1)
            resto = match_inicio.group(2)
            montos = re.findall(r"(\d+\.\d+)", resto)
            monto_final = montos[0] if montos else "0.00"
            desc_limpia = re.split(r"\d+\.\d+", resto)[0].strip()
            resumen_actos.append({"codigo": codigo, "descripcion": desc_limpia, "monto": float(monto_final)})

    datos["actos_resumen"] = resumen_actos
    datos["actos_resumen_str"] = " ; ".join(
        [f"{a['codigo']}|{a['descripcion']}|{a['monto']:.2f}" for a in resumen_actos]
    )

    matches_rubro_a = re.findall(
        r"([\d\.,]+)[\s]*Total Rubro \"A\"|Total Rubro \"A\"[^\d]*([\d\.,]+)",
        texto, re.IGNORECASE,
    )
    numeros_a = [m[0] or m[1] for m in matches_rubro_a if m[0] or m[1]]
    datos["rubro_a"] = float(numeros_a[-1].replace(",", "")) if numeros_a else 0.0

    match_rubro_b = re.search(r'Total Rubro "B"[^\d]*([\d\.,]+)', texto)
    datos["rubro_b"] = float(match_rubro_b.group(1).replace(",", "")) if match_rubro_b else 0.0

    match_rubro_c = re.search(r'Rubro "C"[^\d]*([\d\.,]+)', texto)
    datos["rubro_c"] = float(match_rubro_c.group(1).replace(",", "")) if match_rubro_c else 0.0

    match_rubro_d = re.search(r'Rubro "D"[^\d]*([\d\.,]+)', texto)
    datos["rubro_d"] = float(match_rubro_d.group(1).replace(",", "")) if match_rubro_d else 0.0

    match_total = re.search(r"Total General a Depositar\s*([\d\.,]+)", texto)
    datos["total_general"] = float(match_total.group(1).replace(",", "")) if match_total else 0.0

    # Observaciones via regex en texto plano
    # Se detiene en: doble salto de linea, "LA" (siguiente seccion), "LEY N" (tabla),
    # "Liquidaci" (siguiente seccion), o fin de texto
    match_obs = re.search(
        r"Observaciones\s+([\s\S]*?)(?=\n\s*\n|\n\s*LA\b|\n\s*LEY\s+N|\n\s*Liquidaci|\Z)",
        texto,
    )
    datos["observaciones"] = limpiar_observaciones(match_obs.group(1)) if match_obs else ""

    if procesar_observaciones:
        datos["observaciones_pln"] = procesar_observaciones(datos.get("observaciones", ""))
    elif nlp:
        doc_nlp = nlp(texto[:5000])
        observaciones = []
        for ent in doc_nlp.ents:
            if ent.label_ in ("ORG", "LOC", "PRODUCT"):
                observaciones.append(f"{ent.text} ({ent.label_})")
        datos["observacionNLP"] = " | ".join(observaciones) if observaciones else ""
    else:
        datos["observacionNLP"] = ""

    return datos


# ─────────────────────────────────────────────
# EXTRACCION ESPACIAL (Bounding Boxes)
# ─────────────────────────────────────────────

def extraer_espacial(ruta_pdf, nombre_archivo):
    """Extrae datos usando coordenadas espaciales. Retorna dict o None."""
    try:
        doc = fitz.open(ruta_pdf)
    except Exception:
        return None

    if len(doc) == 0:
        doc.close()
        return None

    page = doc[0]
    lines = get_spatial_lines(page)
    doc.close()

    if not lines:
        return None

    datos = {"archivo_origen": nombre_archivo, "texto_completo": ""}

    def _n(val_line):
        return val_line["texto"] if val_line else None

    # CUIT → a la derecha de "Cuit:"
    cuit_line = value_right_of(lines, "Cuit:")
    if cuit_line:
        cuit_text = cuit_line["texto"]
        # Podria venir con el CUIT pegado: "Cuit: 20-XXXXXXXX-X"
        cuit_match = re.search(r"\b(20|23|27|30|33)-\d{7,9}-\d\b", cuit_text)
        datos["cuit_escribano"] = cuit_match.group(0) if cuit_match else cuit_text
    else:
        datos["cuit_escribano"] = "No encontrado"

    # Nro. Registro → debajo
    nro_line = value_below(lines, "Nro. Registro")
    nro_text = _n(nro_line)
    if nro_text:
        nums = re.findall(r"\d+", nro_text)
        datos["nro_registro"] = int(nums[0]) if nums else 0
    else:
        datos["nro_registro"] = 0

    # Escritura → debajo (formato "NNN / NN")
    esc_line = value_below_concat(lines, "Escritura")
    esc_text = _n(esc_line)
    # Buscar el texto de la misma linea que puede tener "/"
    if esc_text and "/" in esc_text:
        partes_esc = esc_text.split("/")
        nums_izq = re.findall(r"\d+", partes_esc[0])
        nums_der = re.findall(r"\d+", partes_esc[1])
        datos["nro_escritura"] = int(nums_izq[-1]) if nums_izq else 0
        datos["codigo_dj"] = int(nums_der[0]) if nums_der else 0
    elif esc_text:
        nums = re.findall(r"\d+", esc_text)
        datos["nro_escritura"] = int(nums[0]) if nums else 0
        datos["codigo_dj"] = int(nums[1]) if len(nums) > 1 else 0
    else:
        datos["nro_escritura"] = 0
        datos["codigo_dj"] = 0

    # Fecha Acto → debajo
    fa_line = value_below(lines, "Fecha Acto")
    fa_text = _n(fa_line)
    if fa_text:
        fechas = re.findall(r"\d{2}/\d{2}/\d{4}", fa_text)
        datos["fecha_acto"] = fechas[0] if fechas else "No encontrado"
    else:
        datos["fecha_acto"] = "No encontrado"

    # Fecha Vto → debajo
    fv_line = value_below(lines, "Fecha Vto")
    fv_text = _n(fv_line)
    if fv_text:
        fechas = re.findall(r"\d{2}/\d{2}/\d{4}", fv_text)
        datos["fecha_vto"] = fechas[0] if fechas else "No encontrado"
    else:
        datos["fecha_vto"] = "No encontrado"

    # Arancel TIP → debajo
    tip_line = value_below(lines, "Arancel TIP")
    tip_text = _n(tip_line)
    if tip_text:
        nums_tip = re.findall(r"[\d\.,]+", tip_text)
        if nums_tip:
            datos["arancel_tip"] = float(nums_tip[0].replace(",", ""))
        else:
            datos["arancel_tip"] = 0.0
    else:
        datos["arancel_tip"] = 0.0

    # Observaciones → texto debajo de la etiqueta (puede ser multilinea)
    # Usa x_margin_extra=200 porque el campo Observaciones es de ancho completo
    # y el texto real esta muy a la izquierda del label (x~23 vs label center x~264)
    obs_line = value_below(lines, "Observaciones", max_y_dist=50, x_margin_extra=200)
    obs_raw = _n(obs_line) or ""

    # Post-procesar: si el texto capturado es la fila "LEY N°..." (tabla debajo de
    # Observaciones) o "0" / "0.00", tratar como vacio
    if re.match(r'^LEY\s+N', obs_raw, re.IGNORECASE) or obs_raw in ("0", "0.00"):
        obs_raw = ""
    datos["observaciones"] = obs_raw

    # ── Actos, Rubros, Total → se extraen con regex sobre texto legacy ──
    texto_legacy = extraer_texto_pdf_legacy(ruta_pdf)

    # Fallback regex para Observaciones si el metodo espacial no encontro texto real
    if not datos["observaciones"]:
        match_obs = re.search(
            r"Observaciones\s+([\s\S]*?)(?=\n\s*\n|\n\s*LA\b|\n\s*LEY\s+N|\n\s*Liquidaci|\Z)",
            texto_legacy,
        )
        obs_regex = limpiar_observaciones(match_obs.group(1)) if match_obs else ""
        # Usar regex solo si obtuvo texto real (no "0", "Plan Pago" solitario, etc.)
        if obs_regex and obs_regex not in ("0", "0.00") and obs_regex.lower() != "plan pago":
            datos["observaciones"] = obs_regex

    # Actos
    resumen_actos = []
    for line_text in texto_legacy.split("\n"):
        match_inicio = re.search(r"^(\d{4})\s*-\s*(.*)", line_text.strip())
        if match_inicio:
            codigo = match_inicio.group(1)
            resto = match_inicio.group(2)
            montos = re.findall(r"(\d+\.\d+)", resto)
            monto_final = montos[0] if montos else "0.00"
            desc_limpia = re.split(r"\d+\.\d+", resto)[0].strip()
            resumen_actos.append({"codigo": codigo, "descripcion": desc_limpia, "monto": float(monto_final)})

    datos["actos_resumen"] = resumen_actos
    datos["actos_resumen_str"] = " ; ".join(
        [f"{a['codigo']}|{a['descripcion']}|{a['monto']:.2f}" for a in resumen_actos]
    )

    # Rubros
    matches_rubro_a = re.findall(
        r"([\d\.,]+)[\s]*Total Rubro \"A\"|Total Rubro \"A\"[^\d]*([\d\.,]+)",
        texto_legacy, re.IGNORECASE,
    )
    numeros_a = [m[0] or m[1] for m in matches_rubro_a if m[0] or m[1]]
    datos["rubro_a"] = float(numeros_a[-1].replace(",", "")) if numeros_a else 0.0

    match_rubro_b = re.search(r'Total Rubro "B"[^\d]*([\d\.,]+)', texto_legacy)
    datos["rubro_b"] = float(match_rubro_b.group(1).replace(",", "")) if match_rubro_b else 0.0

    match_rubro_c = re.search(r'Rubro "C"[^\d]*([\d\.,]+)', texto_legacy)
    datos["rubro_c"] = float(match_rubro_c.group(1).replace(",", "")) if match_rubro_c else 0.0

    match_rubro_d = re.search(r'Rubro "D"[^\d]*([\d\.,]+)', texto_legacy)
    datos["rubro_d"] = float(match_rubro_d.group(1).replace(",", "")) if match_rubro_d else 0.0

    match_total = re.search(r"Total General a Depositar\s*([\d\.,]+)", texto_legacy)
    datos["total_general"] = float(match_total.group(1).replace(",", "")) if match_total else 0.0

    # Observaciones PLN
    if procesar_observaciones:
        datos["observaciones_pln"] = procesar_observaciones(datos.get("observaciones", ""))
    elif nlp:
        doc_nlp = nlp(texto_legacy[:5000])
        observaciones = []
        for ent in doc_nlp.ents:
            if ent.label_ in ("ORG", "LOC", "PRODUCT"):
                observaciones.append(f"{ent.text} ({ent.label_})")
        datos["observacionNLP"] = " | ".join(observaciones) if observaciones else ""
    else:
        datos["observacionNLP"] = ""

    return datos


# ─────────────────────────────────────────────
# ENTRADA PRINCIPAL
# ─────────────────────────────────────────────

def analizar_dj(ruta_pdf, nombre_archivo):
    """Punto de entrada: intenta extraccion espacial, fallback a regex legacy."""
    datos = extraer_espacial(ruta_pdf, nombre_archivo)
    if datos is not None:
        return datos

    texto = extraer_texto_pdf_legacy(ruta_pdf)
    return extraer_con_regex(texto, nombre_archivo)

# ─────────────────────────────────────────────
# FUNCIONES AUXILIARES (usadas por validador.py)
# ─────────────────────────────────────────────

def limpiar_observaciones(texto):
    """Limpia el texto extraido del campo Observaciones."""
    if not texto:
        return ""
    # Eliminar lineas de tabla "LEY N°... % EXENTO ..." al final
    texto = re.sub(r'\s*LEY\s+N°?\s*\d*\s*%\s*EXENTO\s*\d*\s*$', '', texto, flags=re.IGNORECASE)
    # Eliminar lineas de tabla "LEY N°... % ..." al final (variante sin EXENTO)
    texto = re.sub(r'\s*LEY\s+N°?\s*[\d\s]*%\s*[\d\s]*$', '', texto, flags=re.IGNORECASE)
    # Eliminar espacios/tabs multiples pero mantener saltos de linea significativos
    texto = re.sub(r'[ \t]+', ' ', texto)
    return texto.strip()


def fuzzy_match(descripcion, catalogo_aranceles, umbral=0.65):
    desc_lower = descripcion.lower().strip()
    mejor_match = None
    mejor_score = 0.0

    for arancel in catalogo_aranceles:
        codigo = str(arancel.get("codigoRenta", "")).lower().strip()
        desc_bd = str(arancel.get("descripcion", "")).lower().strip()

        score_codigo = SequenceMatcher(None, desc_lower, codigo).ratio()
        score_desc = SequenceMatcher(None, desc_lower, desc_bd).ratio()
        contiene = 1.0 if (codigo and codigo in desc_lower) or (desc_bd and desc_bd in desc_lower) else 0.0

        score = max(score_codigo, score_desc, contiene * 0.85)

        if score > mejor_score:
            mejor_score = score
            mejor_match = arancel

    if mejor_score >= umbral and mejor_match:
        return mejor_match, mejor_score
    return None, mejor_score
