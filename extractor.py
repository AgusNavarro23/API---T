import fitz  # PyMuPDF
import re
import spacy

try:
    nlp = spacy.load("es_core_news_sm")
except:
    nlp = None

def extraer_texto_pdf(ruta_pdf):
    try:
        doc = fitz.open(ruta_pdf)
        texto_completo = ""
        for pagina in doc:
            texto_completo += pagina.get_text("text", sort=True) + "\n"
        return texto_completo
    except Exception as e:
        return ""

def analizar_dj(ruta_pdf, nombre_archivo):
    texto = extraer_texto_pdf(ruta_pdf)

    if not texto: return None

    lines = texto.split('\n')
    datos = {'archivo_origen': nombre_archivo}

    match_reg = re.search(r'COLEGIO DE ESCRIBANOS DE\s+(\d+)', texto)
    datos['nro_registro'] = int(match_reg.group(1)) if match_reg else 0

    match_cuit = re.search(r'\b(20|23|27|30|33)-\d{7,9}-\d\b', texto)
    datos['cuit_escribano'] = match_cuit.group(0) if match_cuit else "No encontrado"

    fechas = re.findall(r'(\d{2}/\d{2}/\d{4})', texto)
    datos['fecha_acto'] = fechas[1] if len(fechas) > 1 else "No encontrado"

    # EXTRAER ARANCEL TIP
    match_tip = re.search(r'Hon\.? Fact\..*?Arancel TIP[\s\n]+([\d\.,]+)[\s\n]+([\d\.,]+)', texto, re.IGNORECASE)
    
    if match_tip:
        # group(1) es el Honorario, group(2) es el Arancel TIP
        datos['arancel_tip'] = float(match_tip.group(2).replace(',', ''))
    else:
        # Fallback por si "Arancel TIP" aparece solo en alguna otra versión del PDF
        match_tip_fallback = re.search(r'Arancel TIP[\s\n]*([\d\.,]+)', texto, re.IGNORECASE)
        datos['arancel_tip'] = float(match_tip_fallback.group(1).replace(',', '')) if match_tip_fallback else 0.0

    resumen_actos = []
    for line in lines:
        match_inicio = re.search(r'^(\d{4})\s*-\s*(.*)', line.strip())
        if match_inicio:
            codigo = match_inicio.group(1)
            resto_linea = match_inicio.group(2)
            montos = re.findall(r'(\d+\.\d{2})', resto_linea)
            monto_final = montos[0] if montos else "0.00"
            desc_limpia = re.split(r'\d+\.\d{2}', resto_linea)[0].strip()
            # Formato: codigo | descripcion | monto
            resumen_actos.append(f"{codigo}|{desc_limpia}|{monto_final}")
    
    datos['actos_resumen'] = " ; ".join(resumen_actos)
    # ---> NUEVO: EXTRACCIÓN DE RUBROS <---
    # Usamos [^\d]* para ignorar cualquier texto (como "- D.G.R." o "Servicios Sociales") hasta llegar al número
    matches_rubro_a = re.findall(r'([\d\.,]+)[\s]*Total Rubro "A"|Total Rubro "A"[^\d]*([\d\.,]+)', texto, re.IGNORECASE)
    
    # Limpiamos las tuplas vacías que genera la regex
    numeros_a = [m[0] or m[1] for m in matches_rubro_a if m[0] or m[1]]
    datos['rubro_a'] = float(numeros_a[-1].replace(',', '')) if numeros_a else 0.0
    
    match_rubro_b = re.search(r'Total Rubro "B"[^\d]*([\d\.,]+)', texto)
    datos['rubro_b'] = float(match_rubro_b.group(1).replace(',', '')) if match_rubro_b else 0.0

    match_rubro_c = re.search(r'Rubro "C"[^\d]*([\d\.,]+)', texto)
    datos['rubro_c'] = float(match_rubro_c.group(1).replace(',', '')) if match_rubro_c else 0.0

    match_rubro_d = re.search(r'Rubro "D"[^\d]*([\d\.,]+)', texto)
    datos['rubro_d'] = float(match_rubro_d.group(1).replace(',', '')) if match_rubro_d else 0.0

    # Total General
    match_total = re.search(r'Total General a Depositar\s*([\d\.,]+)', texto)
    datos['total_general'] = float(match_total.group(1).replace(',', '')) if match_total else 0.0

    return datos
    match_total = re.search(r'Total General a Depositar\s*([\d\.,]+)', texto)
    datos['total_general'] = float(match_total.group(1).replace(',', '')) if match_total else 0.0

    return datos