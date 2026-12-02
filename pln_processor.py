"""
Motor de Procesamiento de Lenguaje Natural (PLN) para Observaciones Notariales.

Tres ejes de extracción semántica:
1. Clasificación de Intención Jurídica y Mapeo Semántico
2. Detección de Magnitudes Monetarias y Moneda Extranjera
3. Extracción de Multiplicadores Paramétricos por Adyacencia Semántica
"""

import re
from difflib import SequenceMatcher
from datetime import datetime, timedelta
from functools import lru_cache

try:
    import httpx
except ImportError:
    httpx = None

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

try:
    import spacy
    _NLP_SPACY = spacy.load("es_core_news_sm")
except Exception:
    _NLP_SPACY = None


# ─────────────────────────────────────────────────────
# CONSTANTES Y DICCIONARIOS
# ─────────────────────────────────────────────────────

# Eje 1: Diccionario de sinónimos jurídicos → categoría
SINONIMOS_JURIDICOS = {
    # Donaciones
    "donación con reserva de usufructo": "DONACION_USUFRUCTO",
    "donacion con reserva de usufructo": "DONACION_USUFRUCTO",
    "donación de nuda propiedad": "DONACION_NUDA_PROPIEDAD",
    "donacion de nuda propiedad": "DONACION_NUDA_PROPIEDAD",
    "donación simple": "DONACION_SIMPLE",
    "donacion simple": "DONACION_SIMPLE",
    "donación": "DONACION_SIMPLE",
    "donacion": "DONACION_SIMPLE",

    # Ventas
    "venta de nuda propiedad": "VENTA_NUDA_PROPIEDAD",
    "venta de usufructo": "VENTA_USUFRUCTO",
    "venta": "COMPRAVENTA",
    "compraventa": "COMPRAVENTA",
    "compra venta": "COMPRAVENTA",

    # Permuta
    "permuta": "PERMUTA",
    "cambio": "PERMUTA",

    # Hipoteca
    "hipoteca": "HIPOTECA",
    "hipoteca convencional": "HIPOTECA",
    "préstamo hipotecario": "HIPOTECA",
    "prestamo hipotecario": "HIPOTECA",

    # Poder
    "poder": "PODER",
    "poder general": "PODER",
    "poder especial": "PODER",
    "poder notarial": "PODER",

    # Testamento
    "testamento": "TESTAMENTO",
    "testamento abierto": "TESTAMENTO",
    "testamento cerrado": "TESTAMENTO",

    # Exenciones
    "exención": "EXENCION",
    "exencion": "EXENCION",
    "exento": "EXENCION",
    "exenta": "EXENCION",
    "exentos": "EXENCION",
    "exentas": "EXENCION",

    # Otros actos
    "cancelación de hipoteca": "CANCELACION_HIPOTECA",
    "cancelacion de hipoteca": "CANCELACION_HIPOTECA",
    "cancelación": "CANCELACION",
    "cancelacion": "CANCELACION",
    "rectificación": "RECTIFICACION",
    "rectificacion": "RECTIFICACION",
    "inscripción": "INSCRIPCION",
    "inscripcion": "INSCRIPCION",
    "protocolización": "PROTOCOLIZACION",
    "protocolizacion": "PROTOCOLIZACION",
    "inventario": "INVENTARIO",
    "adjudicación": "ADJUDICACION",
    "adjudicacion": "ADJUDICACION",
    "concesión": "CONCESION",
    "concesion": "CONCESION",
    "cesión": "CESION",
    "cesion": "CESION",
    "constitución": "CONSTITUCION",
    "constitucion": "CONSTITUCION",
    "disolución": "DISOLUCION",
    "disolucion": "DISOLUCION",
    "extinción": "EXTINCION",
    "extincion": "EXTINCION",
    "modificación": "MODIFICACION",
    "modificacion": "MODIFICACION",
    "revocación": "REVOCACION",
    "revocacion": "REVOCACION",
    "renuncia": "RENUNCIA",
    "asociación": "ASOCIACION",
    "asociacion": "ASOCIACION",
    "sociedad": "SOCIEDAD",
    "fideicomiso": "FIDEICOMISO",
    "mandato": "MANDATO",
    "arrendamiento": "ARRENDAMIENTO",
    "locación": "LOCACION",
    "locacion": "LOCACION",
    "comodato": "COMODATO",
    "depósito": "DEPOSITO",
    "deposito": "DEPOSITO",
    " fianza": "FIANZA",
    "fianza": "FIANZA",
    "hipoteca": "HIPOTECA",
    "prenda": "PRENDA",
    "anticresis": "ANTICRESIS",
}

# Palabras clave para detectar exenciones fiscales
PATRONES_EXENCION = [
    r"(?:exent[oa]|exenci[oó]n)\s*(?:por\s+)?ley\s+n[°º]?\s*\d+",
    r"ley\s+n[°º]?\s*\d+.*?(?:exent[oa]|exenci[oó]n)",
    r"(?:no\s+grava|no\s+gravan|sin\s+tributación|sin\s+tributacion)",
    r"(?:fall[ao]|resoluc[ió]n)\s+\d+.*?exent[oa]",
]

# Eje 2: Patrones de moneda extranjera
PATRONES_MONEDA = {
    "USD": [
        r"(?:U\$S|U\.S\$|US\$|USD|d[oó]lar(?:es)?|D[OÓ]LAR(?:ES)?)\s*[:\s]?\s*([\d\.,]+)",
        r"([\d\.,]+)\s*(?:U\$S|U\.S\$|US\$|USD|d[oó]lar(?:es)?|D[OÓ]LAR(?:ES)?)",
        r"(?:pesos\s+d[oó]lares|dolares)\s*[:\s]?\s*([\d\.,]+)",
    ],
    "EUR": [
        r"(?:EUR|euro(?:s)?|EURO(?:S)?|€)\s*[:\s]?\s*([\d\.,]+)",
        r"([\d\.,]+)\s*(?:EUR|euro(?:s)?|EURO(?:S)?|€)",
    ],
}

# Patrones para detectar cotización indicada por el escribano
# Formato típico: "u$s 1 = $1.430" o "cotización de u$s 1 $1.430"
PATRONES_COTIZACION_ESCRIBANO = [
    r"u\$s\s*1\s*=\s*\$([\d\.,]+)",  # "u$s 1 = $1.430"
    r"U\$S\s*1\s*=\s*\$([\d\.,]+)",  # "U$S 1 = $1.430"
    r"cotiza(?:ción|cion)\s+(?:de\s+)?u\$s\s*1\s*=\s*\$([\d\.,]+)",  # "cotización de u$s 1 = $1.430"
    r"cada\s+u\$s\s*1\s*=\s*\$([\d\.,]+)",  # "cada u$s 1 = $1.430"
    r"u\$s\s*1\s+(?:a|por)\s+\$([\d\.,]+)",  # "u$s 1 a $1.430"
]

# Palabras clave que indican que el match es parte de una fórmula de cotización
INDICADORES_COTIZACION = [
    r"cotiza(?:ción|cion)",
    r"=\s*\$",
    r"cada\s+u",
    r"(?:a|por)\s+\$",
]


# Cotizaciones por defecto (se actualizan desde la API si está disponible)
COTIZACIONES_DEFAULT = {
    "USD": 1200.00,
    "EUR": 1300.00,
}

# Caché de cotizaciones (se actualiza al inicio de cada día)
_cotizaciones_cache = {
    "cotizaciones": None,
    "fechaConsulta": None,
}


def _es_dia_habil(fecha: datetime) -> bool:
    """Verifica si una fecha es día hábil (lun-vie, no feriado)."""
    return fecha.weekday() < 5 and not _es_feriado(fecha)


def _obtener_dia_habil_anterior(fecha: datetime) -> datetime:
    """Obtiene el día hábil anterior a una fecha dada."""
    anterior = fecha - timedelta(days=1)
    while not _es_dia_habil(anterior):
        anterior -= timedelta(days=1)
    return anterior


# Feriados nacionales fijos (mes, día)
_FERIADOS_FIJOS = {
    (1, 1),    # Año Nuevo
    (3, 24),   # Día Nacional de la Memoria
    (4, 2),    # Día del Veterano y de los Caídos en Malvinas
    (5, 1),    # Día del Trabajador
    (5, 25),   # Revolución de Mayo
    (6, 20),   # Día de la Bandera
    (7, 9),    # Día de la Independencia
    (8, 17),   # Paso a la Inmortalidad del Gral. San Martín
    (10, 12),  # Día del Respeto a la Diversidad Cultural
    (11, 20),  # Día de la Soberanía Nacional
    (12, 8),   # Inmaculada Concepción de María
    (12, 25),  # Navidad
}


def _domingo_pascua(anio: int) -> datetime:
    """Domingo de Pascua (algoritmo de Meeus/Jones/Butcher)."""
    a = anio % 19
    b, c = divmod(anio, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = ((h + l - 7 * m + 114) % 31) + 1
    return datetime(anio, mes, dia)


def _es_feriado(fecha: datetime) -> bool:
    """
    Feriados nacionales: los fijos + Viernes Santo y Lunes/Martes de Carnaval
    (calculados a partir de la Pascua del año de la fecha).
    """
    if (fecha.month, fecha.day) in _FERIADOS_FIJOS:
        return True
    pascua = _domingo_pascua(fecha.year)
    feriados_moviles = {
        (pascua - timedelta(days=2)).date(),   # Viernes Santo
        (pascua - timedelta(days=48)).date(),  # Lunes de Carnaval
        (pascua - timedelta(days=47)).date(),  # Martes de Carnaval
    }
    return fecha.date() in feriados_moviles


def _fetch_cotizacion_bna(fecha_iso: str) -> dict:
    """
    Obtiene cotizaciones del Banco Nación para una fecha específica.
    Usa el endpoint AJAX: /Cotizador/HistoricoPrincipales
    Extrae la cotización de Venta.

    Args:
        fecha_iso: Fecha en formato "yyyy-MM-dd"

    Returns:
        Dict con cotizaciones {'USD': valor_venta, 'EUR': valor_venta}
    """
    if httpx is None or BeautifulSoup is None:
        return {}

    try:
        # Convertir yyyy-MM-dd a dd/mm/yyyy
        fecha_dt = datetime.strptime(fecha_iso, "%Y-%m-%d")
        fecha_bna = fecha_dt.strftime("%d/%m/%Y")

        # Parámetros de la petición
        url = "https://www.bna.com.ar/Cotizador/HistoricoPrincipales"
        params = {
            "id": "billetes",
            "fecha": fecha_bna,
            "idMoneda": ["22", "12"]  # USD y EUR
        }
        headers = {
            "Referer": "https://www.bna.com.ar/Personas",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }

        # Hacer petición GET
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(url, params=params, headers=headers)
            resp.raise_for_status()

        # Parsear HTML
        soup = BeautifulSoup(resp.text, "html.parser")
        tabla = soup.find("table", class_="cotizador")

        if not tabla:
            return {}

        cotizaciones = {}
        for fila in tabla.find_all("tr")[1:]:  # Saltar encabezado
            celdas = fila.find_all("td")
            if len(celdas) >= 3:
                moneda_nombre = celdas[0].get_text(strip=True)
                venta_str = celdas[2].get_text(strip=True)  # Columna Venta

                # Mapear nombre a código
                if "Dolar" in moneda_nombre:
                    codigo = "USD"
                elif "Euro" in moneda_nombre:
                    codigo = "EUR"
                else:
                    continue

                # Solo tomar la primera aparición de cada moneda
                if codigo in cotizaciones:
                    continue

                # Parsear monto (formato BNA: 1420,0000 -> coma es separador decimal)
                try:
                    venta = float(venta_str.replace(",", "."))
                    cotizaciones[codigo] = venta
                except ValueError:
                    continue

        return cotizaciones

    except Exception as e:
        print(f"[PLN] Error al obtener cotizaciones del BNA: {e}")
        return {}


def _fetch_cotizacion_bcra(fecha_iso: str) -> dict:
    """
    Obtiene cotizaciones del BCRA para una fecha específica.

    Args:
        fecha_iso: Fecha en formato "yyyy-MM-dd"

    Returns:
        Dict con cotizaciones {'USD': valor, 'EUR': valor}
    """
    if httpx is None:
        return COTIZACIONES_DEFAULT.copy()

    try:
        url = f"https://api.bcra.gob.ar/estadisticascambiarias/v1.0/Cotizaciones?fecha={fecha_iso}"
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()

            # results es un dict con {"fecha": "...", "detalle": [...]}
            results = data.get("results", {})
            detalle = results.get("detalle", []) if isinstance(results, dict) else []

            cotizaciones = {}
            for item in detalle:
                codigo = item.get("codigoMoneda", "")
                cotizacion = item.get("tipoCotizacion")
                if codigo in ("USD", "EUR") and cotizacion:
                    cotizaciones[codigo] = float(cotizacion)

            # Rellenar faltantes con defaults
            for moneda, default in COTIZACIONES_DEFAULT.items():
                if moneda not in cotizaciones:
                    cotizaciones[moneda] = default

            return cotizaciones

    except Exception as e:
        print(f"[PLN] Error al obtener cotizaciones del BCRA: {e}")
        return COTIZACIONES_DEFAULT.copy()


def _parse_fecha_dj(fecha_dj: str) -> datetime:
    """Parsea fecha de la DJ desde formato 'DD/MM/AAAA'."""
    try:
        return datetime.strptime(fecha_dj, "%d/%m/%Y")
    except (ValueError, TypeError):
        return datetime.now()


def obtener_cotizaciones(fecha_dj: str = None) -> dict:
    """
    Obtiene las cotizaciones del día hábil anterior a la fecha de la DJ.
    Intenta BNA primero, luego BCRA como fallback.

    Args:
        fecha_dj: Fecha de la DJ en formato "DD/MM/AAAA"

    Returns:
        Dict con cotizaciones {'USD': valor, 'EUR': valor}
    """
    # Calcular fecha de consulta: día hábil anterior a la DJ
    if fecha_dj:
        fecha_dj_dt = _parse_fecha_dj(fecha_dj)
    else:
        fecha_dj_dt = datetime.now()

    fecha_consulta = _obtener_dia_habil_anterior(fecha_dj_dt)
    fecha_iso = fecha_consulta.strftime("%Y-%m-%d")

    # Caché por fecha de consulta
    if (_cotizaciones_cache["fechaConsulta"] == fecha_consulta.date()
            and _cotizaciones_cache["cotizaciones"] is not None):
        return _cotizaciones_cache["cotizaciones"]

    # 1. Intentar BNA primero
    cotizaciones = _fetch_cotizacion_bna(fecha_iso)

    # 2. Fallback a BCRA si BNA falla
    if not cotizaciones:
        cotizaciones = _fetch_cotizacion_bcra(fecha_iso)

    # 3. Rellenar faltantes con defaults
    for moneda, default in COTIZACIONES_DEFAULT.items():
        if moneda not in cotizaciones:
            cotizaciones[moneda] = default

    # Guardar en caché
    _cotizaciones_cache["cotizaciones"] = cotizaciones
    _cotizaciones_cache["fechaConsulta"] = fecha_consulta.date()

    return cotizaciones

# Eje 3: Entidades que requieren multiplicadores
ENTIDADES_MULTIPLICADORAS = {
    "PODER": {
        "keywords_cantidad": [
            "otorgantes", "poderdantes", "mandantes", "apoderados",
            "otorgante", "poderdante", "mandante", "apoderado",
            "firmantes", "firmante",
        ],
        "keywords_num_texto": {
            "uno": 1, "un": 1, "una": 1,
            "dos": 2, "dos": 2,
            "tres": 3,
            "cuatro": 4,
            "cinco": 5,
            "seis": 6,
            "siete": 7,
            "ocho": 8,
            "nueve": 9,
            "diez": 10,
            "once": 11,
            "doce": 12,
            "trece": 13,
            "catorce": 14,
            "quince": 15,
        },
    },
    "TESTAMENTO": {
        "keywords_cantidad": [
            "herederos", "heredero", "heredera", "herederas",
            "legatarios", "legatario", "legataria", "legatarias",
            "beneficiarios", "beneficiario", "beneficiaria",
        ],
        "keywords_num_texto": {
            "uno": 1, "un": 1, "una": 1,
            "dos": 2,
            "tres": 3,
            "cuatro": 4,
            "cinco": 5,
        },
    },
    "FIDEICOMISO": {
        "keywords_cantidad": [
            "fideicomitentes", "fideicomitente",
            "fiduciarios", "fiduciario",
            "beneficiarios", "beneficiario",
        ],
        "keywords_num_texto": {
            "uno": 1, "un": 1, "una": 1,
            "dos": 2,
            "tres": 3,
        },
    },
    "SOCIEDAD": {
        "keywords_cantidad": [
            "socios", "socio", "asociados", "asociado",
            "miembros", "miembro", "integrantes", "integrante",
            "accionistas", "accionista",
        ],
        "keywords_num_texto": {
            "uno": 1, "un": 1, "una": 1,
            "dos": 2,
            "tres": 3,
            "cuatro": 4,
            "cinco": 5,
        },
    },
}


# ─────────────────────────────────────────────────────
# FUNCIONES AUXILIARES
# ─────────────────────────────────────────────────────

def normalizar_monto_argentina(monto_str: str) -> float:
    """Convierte un monto en formato argentino (1.234,56) a float (1234.56)."""
    if not monto_str:
        return 0.0
    # Eliminar espacios
    monto_str = monto_str.strip()
    # Si tiene coma y punto, asumir formato argentino (1.234,56)
    if "," in monto_str and "." in monto_str:
        # Eliminar puntos de miles, reemplazar coma por punto
        monto_str = monto_str.replace(".", "").replace(",", ".")
    elif "," in monto_str:
        # Solo coma: puede ser separador decimal (1234,56) o de miles (1,234)
        partes = monto_str.split(",")
        if len(partes) == 2 and len(partes[1]) <= 2:
            # Separador decimal: 1234,56
            monto_str = monto_str.replace(",", ".")
        else:
            # Separador de miles: 1,234
            monto_str = monto_str.replace(",", "")
    elif "." in monto_str:
        # Solo punto: verificar si es separador de miles o decimal
        partes = monto_str.split(".")
        if len(partes) > 2:
            # Multiples puntos (ej: 1.000.000, 1.430.000) → todos son separadores de miles
            monto_str = monto_str.replace(".", "")
        elif len(partes) == 2 and len(partes[1]) == 3:
            # 3 dígitos después del punto = separador de miles (ej: 403.000)
            monto_str = monto_str.replace(".", "")
        # Si tiene 1-2 dígitos o más de 3, es decimal (ej: 1.5, 1.4300)
    try:
        return float(monto_str)
    except ValueError:
        return 0.0


def texto_a_numero(texto: str) -> int:
    """Convierte un número en texto a entero (ej: 'tres' → 3)."""
    if not texto:
        return 0
    texto = texto.lower().strip()
    # Si es dígito directo
    if texto.isdigit():
        return int(texto)
    # Buscar en el diccionario de números en texto
    for entidad_config in ENTIDADES_MULTIPLICADORAS.values():
        if texto in entidad_config["keywords_num_texto"]:
            return entidad_config["keywords_num_texto"][texto]
    return 0


def calcular_similitud(texto1: str, texto2: str) -> float:
    """Calcula similitud entre dos textos usando SequenceMatcher."""
    return SequenceMatcher(None, texto1.lower(), texto2.lower()).ratio()


def buscar_con_fuzzy(texto: str, diccionario: dict, umbral: float = 0.6) -> tuple:
    """Busca en un diccionario usando fuzzy matching. Devuelve (clave, valor, score)."""
    texto_lower = texto.lower().strip()
    mejor_clave = None
    mejor_valor = None
    mejor_score = 0.0

    for clave, valor in diccionario.items():
        # Primero intentar coincidencia exacta o por palabra completa
        clave_norm = clave.strip()
        if clave_norm and re.search(r"\b" + re.escape(clave_norm) + r"\b", texto_lower):
            return clave, valor, 1.0

        # Luego fuzzy matching
        score = calcular_similitud(texto_lower, clave)
        if score > mejor_score:
            mejor_score = score
            mejor_clave = clave
            mejor_valor = valor

    if mejor_score >= umbral:
        return mejor_clave, mejor_valor, mejor_score
    return None, None, 0.0


# ─────────────────────────────────────────────────────
# EJE 1: CLASIFICACIÓN DE INTENCIÓN JURÍDICA
# ─────────────────────────────────────────────────────

def clasificar_intencion_juridica(texto: str) -> dict:
    """
    Clasifica la intención jurídica del texto de observaciones.

    Returns:
        dict con keys: intencion_detectada, confianza, texto_original,
                       acto_notarial, es_exencion_fiscal
    """
    if not texto or not texto.strip():
        return {
            "intencion_detectada": None,
            "confianza": 0.0,
            "texto_original": "",
            "acto_notarial": None,
            "es_exencion_fiscal": False,
            "detalles": [],
        }

    texto_limpio = texto.strip()
    detalles = []

    # 1. Detectar si es exención fiscal
    es_exencion = False
    for patron in PATRONES_EXENCION:
        if re.search(patron, texto_limpio, re.IGNORECASE):
            es_exencion = True
            detalles.append(f"Exención fiscal detectada: patrón '{patron}'")
            break

    # 2. Buscar intención jurídica en el diccionario
    intencion, categoria, score = buscar_con_fuzzy(
        texto_limpio, SINONIMOS_JURIDICOS, umbral=0.55
    )

    # 3. Si no encontró con fuzzy, intentar con regex específicas
    if not intencion:
        patrones_acto = [
            (r"(?:donación|donacion).*?(?:usufructo|nuda\s+propiedad)", "DONACION"),
            (r"(?:venta|compraventa|compra\s+venta)", "COMPRAVENTA"),
            (r"(?:permuta|cambio)", "PERMUTA"),
            (r"(?:hipoteca|préstamo\s+hipotecario)", "HIPOTECA"),
            (r"(?:poder|mandato)", "PODER"),
            (r"(?:testamento)", "TESTAMENTO"),
            (r"(?:cancelación|cancelacion)", "CANCELACION"),
            (r"(?:inscripción|inscripcion)", "INSCRIPCION"),
            (r"(?:protocolización|protocolizacion)", "PROTOCOLIZACION"),
            (r"(?:rectificación|rectificacion)", "RECTIFICACION"),
        ]
        for patron, categoria in patrones_acto:
            match = re.search(patron, texto_limpio, re.IGNORECASE)
            if match:
                intencion = match.group(0)
                categoria = categoria
                score = 0.8
                detalles.append(f"Regex detectó: '{patron}' → {categoria}")
                break

    # 4. Validar confianza mínima del 80%
    confianza_final = round(score, 2) if score else 0.0
    if confianza_final < 0.80:
        categoria = None
        acto_notarial = None
        detalles.append(f"Confianza insuficiente ({confianza_final:.0%} < 80%). Intención descartada.")
    else:
        # Extraer el tipo base de la categoría
        parts = categoria.split("_") if categoria else []
        acto_notarial = parts[0] if parts else None

    resultado = {
        "intencion_detectada": categoria,
        "confianza": confianza_final,
        "texto_original": texto_limpio,
        "acto_notarial": acto_notarial,
        "es_exencion_fiscal": es_exencion,
        "detalles": detalles,
    }

    return resultado


# ─────────────────────────────────────────────────────
# EJE 2: DETECCIÓN DE MONETAS MONETARIAS Y MONEDA EXTRANJERA
# ─────────────────────────────────────────────────────

def extraer_cotizacion_escribano(texto: str) -> dict:
    """
    Extrae la cotización indicada por el escribano en el texto.
    Detecta patrones como "u$s 1 = $1.430".

    Args:
        texto: Texto de observaciones

    Returns:
        dict con keys: cotizacion, posicion_texto, texto_match, moneda
    """
    if not texto or not texto.strip():
        return {}

    for patron in PATRONES_COTIZACION_ESCRIBANO:
        match = re.search(patron, texto, re.IGNORECASE)
        if match:
            cotizacion_str = match.group(1)
            # Parsear cotización: formato argentino con punto como separador de miles
            # Ej: "1.430" = 1430, "1.234,56" = 1234.56
            cotizacion = _parsear_cotizacion(cotizacion_str)
            if cotizacion > 0:
                return {
                    "cotizacion": cotizacion,
                    "posicion_texto": (match.start(), match.end()),
                    "texto_match": match.group(0),
                    "moneda": "USD",  # Por ahora solo detectamos USD
                }

    return {}


def _parsear_cotizacion(valor_str) -> float:
    """
    Parsea una cotización en formato argentino.
    Ejemplos: "1.430" -> 1430, "1.234,56" -> 1234.56
    """
    if not valor_str:
        return 0.0
    valor_str = valor_str.strip()
    if not valor_str:
        return 0.0

    # Si tiene coma y punto, asumir formato argentino (1.234,56)
    if "," in valor_str and "." in valor_str:
        valor_str = valor_str.replace(".", "").replace(",", ".")
    elif "," in valor_str:
        # Solo coma: separador decimal o de miles
        partes = valor_str.split(",")
        if len(partes) == 2 and len(partes[1]) <= 2:
            valor_str = valor_str.replace(",", ".")
        else:
            valor_str = valor_str.replace(",", "")
    elif "." in valor_str:
        # Solo punto: verificar si es separador de miles o decimal
        partes = valor_str.split(".")
        if len(partes) > 2:
            # Multiples puntos (ej: 1.234.567) → todos son separadores de miles
            valor_str = valor_str.replace(".", "")
        elif len(partes) == 2 and len(partes[1]) == 3:
            # 3 dígitos después del punto = separador de miles (ej: 1.430)
            valor_str = valor_str.replace(".", "")
        # Si tiene 1-2 dígitos o más de 3, es decimal (ej: 1.5, 1.4300)

    try:
        return float(valor_str)
    except ValueError:
        return 0.0


def detectar_montos_moneda_extranjera(texto: str, fecha_dj: str = None) -> list:
    """
    Detecta montos en moneda extranjera dentro del texto.
    Filtra fórmulas de cotización del escribano y agrega comparación.

    Args:
        texto: Texto de observaciones
        fecha_dj: Fecha de la DJ en formato "DD/MM/AAAA" (opcional)

    Returns:
        Lista de dicts con keys: moneda, monto_original, monto_numerico,
                                  cotizacion_bna, cotizacion_escribano,
                                  diferencia, diferencia_porcentual,
                                  monto_en_pesos, posicion_texto
    """
    if not texto or not texto.strip():
        return []

    # Obtener cotizaciones desde la API (BNA/BCRA)
    cotizaciones_bna = obtener_cotizaciones(fecha_dj)

    # Extraer cotización del escribano (ej: "u$s 1 = $1.430")
    cotizacion_escribano = extraer_cotizacion_escribano(texto)

    resultados = []
    texto_upper = texto.upper()

    for moneda, patrones in PATRONES_MONEDA.items():
        for patron in patrones:
            for match in re.finditer(patron, texto, re.IGNORECASE):
                # El monto puede estar en grupo 1 o ser todo el match
                if match.lastindex and match.lastindex >= 1:
                    monto_str = match.group(1)
                else:
                    # Intentar extraer el número del match completo
                    nums = re.findall(r"[\d\.,]+", match.group(0))
                    monto_str = nums[0] if nums else None

                if monto_str:
                    monto_numerico = normalizar_monto_argentina(monto_str)

                    # Filtrar montos que son parte de fórmula de cotización
                    # Si el monto es 1 (o muy pequeño) y está cerca de "=" o "cotización", skip
                    if monto_numerico <= 1:
                        # Verificar si es parte de fórmula de cotización
                        es_formula = False
                        for ind in INDICADORES_COTIZACION:
                            if re.search(ind, texto[max(0, match.start()-30):match.end()+30], re.IGNORECASE):
                                es_formula = True
                                break
                        if es_formula:
                            continue

                    cotizacion_bna = cotizaciones_bna.get(moneda, 0.0)
                    monto_en_pesos = monto_numerico * cotizacion_bna

                    # Calcular diferencia con cotización del escribano
                    diferencia = None
                    diferencia_porcentual = None
                    cot_escribano_val = None

                    if (cotizacion_escribano
                            and cotizacion_escribano.get("moneda") == moneda
                            and cotizacion_escribano.get("cotizacion", 0) > 0):
                        cot_escribano_val = cotizacion_escribano["cotizacion"]
                        diferencia = round(cot_escribano_val - cotizacion_bna, 2)
                        if cotizacion_bna > 0:
                            diferencia_porcentual = round(
                                (diferencia / cotizacion_bna) * 100, 2
                            )

                    resultados.append({
                        "moneda": moneda,
                        "monto_original": monto_str,
                        "monto_numerico": monto_numerico,
                        "cotizacion_bna": cotizacion_bna,
                        "cotizacion_escribano": cot_escribano_val,
                        "diferencia": diferencia,
                        "diferencia_porcentual": diferencia_porcentual,
                        "monto_en_pesos": round(monto_en_pesos, 2),
                        "posicion_texto": (match.start(), match.end()),
                        "texto_match": match.group(0),
                    })

    # Eliminar duplicados por posición
    vistos = set()
    resultados_unicos = []
    for r in resultados:
        clave = (r["moneda"], r["posicion_texto"])
        if clave not in vistos:
            vistos.add(clave)
            resultados_unicos.append(r)

    return resultados_unicos


# ─────────────────────────────────────────────────────
# EJE 3: EXTRACCIÓN DE MULTIPLICADORES PARAMÉTRICOS
# ─────────────────────────────────────────────────────

def _extraer_multiplicador_spacy(ventana: str, keywords_cantidad: list, ventana_inicio: int, entidad: str) -> dict | None:
    """Usa el analizador sintáctico de dependencias de SpaCy (si está disponible) para cuantificadores."""
    if _NLP_SPACY is None:
        return None
    try:
        doc = _NLP_SPACY(ventana)
        kw_set = {k.lower() for k in keywords_cantidad}
        for token in doc:
            if token.text.lower() in kw_set or token.lemma_.lower() in kw_set:
                # Buscar hijos directos o token inmediato previo con cuantificador numérico
                candidatos = list(token.children)
                if token.i > 0:
                    candidatos.append(doc[token.i - 1])
                if token.i + 1 < len(doc):
                    candidatos.append(doc[token.i + 1])
                for cand in candidatos:
                    if cand.pos_ in ("NUM", "DET") or cand.dep_ in ("nummod", "det"):
                        cant = texto_a_numero(cand.text)
                        if cant > 0:
                            return {
                                "entidad": entidad,
                                "cantidad_extraida": cant,
                                "fuente": f"{cand.text} {token.text}",
                                "posicion_texto": (
                                    ventana_inicio + min(cand.idx, token.idx),
                                    ventana_inicio + max(cand.idx + len(cand.text), token.idx + len(token.text)),
                                ),
                                "ventana_texto": ventana.strip(),
                            }
    except Exception:
        return None
    return None


def extraer_multiplicadores(texto: str, intencion_detectada: str = None) -> dict:
    """
    Extrae multiplicadores paramétricos por adyacencia semántica.

    Args:
        texto: Texto de observaciones
        intencion_detectada: Categoría detectada en Eje 1 (opcional)

    Returns:
        dict con keys: entidad, cantidad_extraida, fuente, posicion_texto
    """
    if not texto or not texto.strip():
        return {
            "entidad": None,
            "cantidad_extraida": 0,
            "fuente": None,
            "posicion_texto": None,
        }

    texto_lower = texto.lower()

    # Determinar qué entidades buscar
    entidades_a_buscar = list(ENTIDADES_MULTIPLICADORAS.keys())
    if intencion_detectada:
        # Priorizar la entidad detectada
        entidades_a_buscar = [intencion_detectada] + [
            e for e in entidades_a_buscar if e != intencion_detectada
        ]

    for entidad in entidades_a_buscar:
        config = ENTIDADES_MULTIPLICADORAS.get(entidad)
        if not config:
            continue

        # Buscar la entidad en el texto
        entidad_match = re.search(
            r"\b" + re.escape(entidad.lower()) + r"\b",
            texto_lower,
        )
        if not entidad_match:
            continue

        # Definir ventana de búsqueda alrededor de la entidad
        ventana_inicio = max(0, entidad_match.start() - 80)
        ventana_fin = min(len(texto), entidad_match.end() + 80)
        ventana = texto[ventana_inicio:ventana_fin]
        ventana_lower = ventana.lower()

        # 1. Intentar extracción sintáctica con SpaCy (dependencias / POS)
        spacy_res = _extraer_multiplicador_spacy(ventana, config["keywords_cantidad"], ventana_inicio, entidad)
        if spacy_res and spacy_res.get("cantidad_extraida", 0) > 0:
            return spacy_res

        # 2. Fallback por ventana y adyacencia regex
        for keyword in config["keywords_cantidad"]:
            keyword_match = re.search(
                r"\b" + re.escape(keyword.lower()) + r"\b",
                ventana_lower,
            )
            if not keyword_match:
                continue

            # Buscar número adyacente al keyword
            # Patrón: número (dígito o texto) antes o después del keyword
            patron_numero = (
                r"(\d+"
                + "|"
                + "|".join(config["keywords_num_texto"].keys())
                + r")"
            )

            # Buscar antes del keyword
            antes = ventana_lower[:keyword_match.start()]
            num_match_antes = re.search(patron_numero + r"\s*$", antes)

            # Buscar después del keyword
            despues = ventana_lower[keyword_match.end():]
            num_match_despues = re.search(r"^\s*" + patron_numero, despues)

            cantidad = 0
            fuente = None
            posicion = None

            if num_match_despues:
                num_texto = num_match_despues.group(1)
                cantidad = texto_a_numero(num_texto)
                fuente = f"{num_texto} {keyword}"
                posicion = (
                    ventana_inicio + keyword_match.end() + num_match_despues.start(),
                    ventana_inicio + keyword_match.end() + num_match_despues.end(),
                )
            elif num_match_antes:
                num_texto = num_match_antes.group(1)
                cantidad = texto_a_numero(num_texto)
                fuente = f"{keyword} {num_texto}"
                posicion = (
                    ventana_inicio + num_match_antes.start(),
                    ventana_inicio + num_match_antes.end(),
                )

            if cantidad > 0:
                return {
                    "entidad": entidad,
                    "cantidad_extraida": cantidad,
                    "fuente": fuente,
                    "posicion_texto": posicion,
                    "ventana_texto": ventana.strip(),
                }

    # Si no encontró nada, devolver vacío
    return {
        "entidad": None,
        "cantidad_extraida": 0,
        "fuente": None,
        "posicion_texto": None,
    }


# ─────────────────────────────────────────────────────
# PUNTO DE ENTRADA PRINCIPAL
# ─────────────────────────────────────────────────────

def procesar_observaciones(texto: str, fecha_dj: str = None, cotizaciones: dict = None) -> dict:
    """
    Punto de entrada principal. Procesa el texto de observaciones usando
    los tres ejes de extracción semántica.

    Args:
        texto: Texto del campo Observaciones de la DJ
        fecha_dj: Fecha de la DJ en formato "DD/MM/AAAA" (opcional, para cotización)
        cotizaciones: Diccionario personalizado de cotizaciones (opcional)

    Returns:
        dict con toda la información extraída
    """
    # Eje 1: Clasificación de intención jurídica
    intencion = clasificar_intencion_juridica(texto)

    # Eje 2: Detección de moneda extranjera (usa API para cotización)
    montos = detectar_montos_moneda_extranjera(texto, fecha_dj)

    # Extraer cotización del escribano por separado
    cotizacion_escribano = extraer_cotizacion_escribano(texto)

    # Eje 3: Extracción de multiplicadores
    multiplicadores = extraer_multiplicadores(texto, intencion.get("intencion_detectada"))

    # Calcular total en pesos si hay montos en moneda extranjera
    total_en_pesos_moneda_extranjera = sum(m["monto_en_pesos"] for m in montos)

    resultado = {
        "texto_original": texto,
        "intencion_juridica": intencion,
        "cotizacion_escribano": cotizacion_escribano,
        "montos_moneda_extranjera": montos,
        "multiplicadores": multiplicadores,
        "total_en_pesos_moneda_extranjera": round(total_en_pesos_moneda_extranjera, 2),
        "resumen": _generar_resumen(intencion, montos, multiplicadores, cotizacion_escribano),
    }

    return resultado


def _generar_resumen(intencion: dict, montos: list, multiplicadores: dict, cotizacion_escribano: dict = None) -> str:
    """Genera un resumen legible del análisis PLN."""
    partes = []

    # Intención jurídica
    if intencion.get("intencion_detectada"):
        partes.append(
            f"Acto detectado: {intencion['intencion_detectada']} "
            f"(confianza: {intencion['confianza']:.0%})"
        )
        if intencion.get("es_exencion_fiscal"):
            partes.append("Exención fiscal detectada")

    # Moneda extranjera
    if montos:
        for m in montos:
            partes.append(
                f"Moneda extranjera: {m['moneda']} {m['monto_original']} "
                f"= ${m['monto_en_pesos']:,.2f} ARS"
            )
            # Comparación de cotizaciones
            if m.get("diferencia_porcentual") is not None:
                dif = m["diferencia_porcentual"]
                signo = "+" if dif > 0 else ""
                partes.append(
                    f"Cotización BNA: ${m['cotizacion_bna']:,.2f} vs "
                    f"Escribano: ${m['cotizacion_escribano']:,.2f} "
                    f"({signo}{dif}%)"
                )

    # Multiplicadores
    if multiplicadores.get("cantidad_extraida", 0) > 0:
        partes.append(
            f"Multiplicador: {multiplicadores['entidad']} con "
            f"{multiplicadores['cantidad_extraida']} unidades "
            f"('{multiplicadores['fuente']}')"
        )

    return " | ".join(partes) if partes else "Sin hallazgos significativos"
