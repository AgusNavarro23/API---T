import os
import re
import json
import uuid
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, date
from difflib import SequenceMatcher
import httpx
from dotenv import load_dotenv

load_dotenv()

EPSILON = Decimal("0.01")
FUZZY_AUTO_THRESHOLD = 0.85
FUZZY_WARN_THRESHOLD = 0.70

def _to_dec(val) -> Decimal:
    if val is None or val == "":
        return Decimal("0")
    try:
        return Decimal(str(val))
    except Exception:
        return Decimal("0")

def _round2(dec_val: Decimal) -> float:
    return float(dec_val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

NEXTJS_API_URL = os.getenv("NEXTJS_API_URL", "http://localhost:3000")
JWT_SECRET = os.getenv("JWT_SECRET", "notaria-digital-secret-key-change-in-production")


def _get_headers():
    """Genera headers con el token JWT para autenticarse contra Next.js API."""
    import jwt
    token = jwt.encode(
        {"userId": "fastapi-worker", "role": "ADMIN"},
        JWT_SECRET,
        algorithm="HS256",
    )
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def fetch_escribanos():
    """Obtiene lista de escribanos desde Next.js API via Prisma."""
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(f"{NEXTJS_API_URL}/api/escribanos", headers=_get_headers())
            resp.raise_for_status()
            return resp.json()
    except Exception as e:
        print(f"Error al obtener escribanos desde Next.js API: {e}")
        return []


def fetch_aranceles():
    """Obtiene lista de aranceles desde Next.js API via Prisma."""
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(f"{NEXTJS_API_URL}/api/aranceles", headers=_get_headers())
            resp.raise_for_status()
            return resp.json()
    except Exception as e:
        print(f"Error al obtener aranceles desde Next.js API: {e}")
        return []


def check_duplicado(nro_registro: int, anio: int, numerodj: int, codigodj: int) -> tuple:
    """Consulta a Next.js API si ya existen declaraciones para (registro, anio, numerodj, codigodj)."""
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(
                f"{NEXTJS_API_URL}/api/verificaciones/check-duplicado",
                params={"registro": nro_registro, "anio": anio, "numerodj": numerodj, "codigodj": codigodj},
                headers=_get_headers(),
            )
            resp.raise_for_status()
            data = resp.json()
            if data.get("duplicado"):
                return True, f"Posible duplicidad: ya existe una declaracion con Registro {nro_registro}, año {anio}, DJ N° {numerodj}, Código {codigodj}."
            return False, ""
    except Exception as e:
        print(f"Error al verificar duplicidad: {e}")
        return False, ""


def calcular_honorario(monto, arancel, cantidad_adicionales=0):
    """Calcula honorario usando el arancel base (fallback si no hay reglas)."""
    if not arancel:
        return 0.0
    return _calcular_con_params(
        monto,
        arancel.get("minimo", 0),
        arancel.get("maximo", 0),
        arancel.get("porcentaje1", 0),
        arancel.get("porcentaje2", 0),
        arancel.get("porcentaje3", 0),
        arancel.get("adicional", 0),
        cantidad_adicionales,
    )


def seleccionar_regla(arancel, monto, cantidad_actos):
    """Selecciona la regla aplicable segun contexto. Devuelve dict de parametros o None."""
    reglas = arancel.get("reglas") or []
    if not reglas:
        return None

    # 1. Exento (monto=0) -> regla EXENTO
    if monto == 0:
        for r in reglas:
            if r.get("tipo") == "EXENTO":
                return r

    # 2. Combinado (mas de 1 acto en la DJ) -> regla COMBINADO
    if cantidad_actos > 1:
        for r in reglas:
            if r.get("tipo") == "COMBINADO":
                return r

    # 3. Individual -> regla INDIVIDUAL
    for r in reglas:
        if r.get("tipo") == "INDIVIDUAL":
            return r

    return None


def calcular_honorario_con_regla(monto, arancel, cantidad_actos, cantidad_adicionales=0):
    """Calcula honorario seleccionando la regla aplicable."""
    regla = seleccionar_regla(arancel, monto, cantidad_actos)
    if regla:
        tc = regla.get("tipoCalculo", "NORMAL")
        if tc == "PORCENTAJE_SOBRE_TOTAL":
            return 0.0  # Se calcula en segunda pasada
        return _calcular_con_params(
            monto,
            regla.get("minimo", 0),
            regla.get("maximo", 0),
            regla.get("porcentaje1", 0),
            regla.get("porcentaje2", 0),
            regla.get("porcentaje3", 0),
            regla.get("adicional", 0),
            cantidad_adicionales,
        )
    tc = arancel.get("tipoCalculo", "NORMAL")
    if tc == "PORCENTAJE_SOBRE_TOTAL":
        return 0.0  # Se calcula en segunda pasada
    return calcular_honorario(monto, arancel, cantidad_adicionales)


def _calcular_con_params(monto, minimo, maximo, porcentaje1, porcentaje2, porcentaje3, adicional, cantidad_adicionales=0):
    """Logica base de calculo de honorario con precision Decimal."""
    d_monto = _to_dec(monto)
    d_min = _to_dec(minimo)
    d_max = _to_dec(maximo)
    d_p1 = _to_dec(porcentaje1)
    d_p2 = _to_dec(porcentaje2)
    d_p3 = _to_dec(porcentaje3)
    d_adic = _to_dec(adicional)
    d_cant = _to_dec(cantidad_adicionales)
    cien = Decimal("100")

    honorario = Decimal("0")

    if d_max > 0 and d_monto > d_max and d_p2 > 0:
        base_fija = (d_max * (d_p1 / cien)) if d_p1 > 0 else d_min
        excedente = d_monto - d_max
        calculo_excedente = (excedente * (d_p2 / cien)) if d_p2 > 0 else Decimal("0")
        honorario = base_fija + calculo_excedente
    else:
        honorario = (d_monto * (d_p1 / cien)) if d_p1 > 0 else Decimal("0")
        # Cuando porcentaje2 == 0, maximo representa el tope maximo del honorario
        if d_max > 0 and d_p2 == 0 and d_max >= d_min and honorario > d_max:
            honorario = d_max

    if d_min > 0 and honorario < d_min:
        honorario = d_min

    if d_cant > 0:
        honorario += d_adic * d_cant

    if d_p3 > 0:
        honorario += (d_p3 / cien) * honorario

    return _round2(honorario)


def fuzzy_match_arancel(descripcion, aranceles, umbral=0.65):
    desc_lower = descripcion.lower().strip()
    mejor_match = None
    mejor_score = 0.0

    for arancel in aranceles:
        codigo = str(arancel.get("codigoRenta", "")).lower().strip()
        desc_bd = str(arancel.get("descripcion", "")).lower().strip()

        score_codigo = SequenceMatcher(None, desc_lower, codigo).ratio()
        score_desc = SequenceMatcher(None, desc_lower, desc_bd).ratio()
        contiene = 1.0 if (codigo and codigo in desc_lower) or (desc_bd and desc_bd in desc_lower) else 0.0

        score = max(score_codigo, score_desc, contiene * 0.85)

        if score > mejor_score:
            mejor_score = score
            mejor_match = arancel

    if mejor_score >= umbral and mejor_match is not None:
        return mejor_match, mejor_score
    return None, mejor_score


ESTADOS_ACTIVOS = {"activo", "habilitado"}


def validar_identidad(row, escribanos):
    reg_dj = str(row["nro_registro"]).strip()
    cuit_dj = str(row["cuit_escribano"]).strip()
    partes = cuit_dj.split("-")
    dni_extraido = partes[1].strip() if len(partes) == 3 else re.sub(r"\D", "", cuit_dj)[2:-1]
    dni_limpio = dni_extraido.lstrip("0")

    esc_reg = [e for e in escribanos if str((e.get("registro") or {}).get("numero", "")).strip() == reg_dj]

    if not esc_reg:
        return True, f"[IDENTIDAD] El Registro N° {reg_dj} declarado en el documento no existe en la Base de Datos."

    match = [e for e in esc_reg if str(e.get("dni", "")).strip() == dni_limpio]
    if not match:
        dnis_autorizados = ", ".join([e.get("dni", "") for e in esc_reg])
        msg = f"[IDENTIDAD] Identidad no autorizada: El DNI ({dni_limpio}) extraido del PDF no coincide con los Escribanos autorizados para el Registro {reg_dj} (DNI Esperados: {dnis_autorizados})."
        return True, msg

    escribano = match[0]
    estado_esc = str(escribano.get("estado") or "Activo").strip().lower()
    if estado_esc not in ESTADOS_ACTIVOS:
        return True, f"[IDENTIDAD] Escribano inactivo/inhabilitado ({escribano.get('estado')}) a la fecha del acto: {escribano.get('nombre', '')}."

    estado_reg = str((escribano.get("registro") or {}).get("estado") or "Activo").strip().lower()
    if estado_reg not in ESTADOS_ACTIVOS:
        return True, f"[IDENTIDAD] El Registro N° {reg_dj} figura inactivo ({(escribano.get('registro') or {}).get('estado')})."

    return False, escribano["nombre"]


def validar_temporalidad(row, escribanos):
    motivos = []
    fecha_acto_str = row.get("fecha_acto", "")

    try:
        fecha_acto = datetime.strptime(fecha_acto_str, "%d/%m/%Y").date()
    except (ValueError, TypeError):
        motivos.append(f"[TEMPORAL] Fecha de acto invalida o no encontrada: '{fecha_acto_str}'.")
        return motivos

    hoy = date.today()
    if fecha_acto > hoy:
        motivos.append(f"[TEMPORAL] Fecha futura detectada: {fecha_acto_str}. La fecha del acto no puede ser posterior a la fecha actual.")

    fecha_vto_str = row.get("fecha_vto", "")
    fecha_vto = None
    if fecha_vto_str and str(fecha_vto_str).strip().lower() != "no encontrado":
        try:
            fecha_vto = datetime.strptime(str(fecha_vto_str).strip(), "%d/%m/%Y").date()
            if fecha_vto < fecha_acto:
                motivos.append(f"[TEMPORAL] Inconsistencia cronologica: la fecha de vencimiento ({fecha_vto_str}) es anterior a la fecha del acto ({fecha_acto_str}).")
        except (ValueError, TypeError):
            pass

    fecha_pago_str = row.get("fecha_pago")
    if fecha_vto and fecha_pago_str:
        try:
            fp_raw = str(fecha_pago_str).strip()
            fecha_pago = datetime.strptime(fp_raw, "%d/%m/%Y").date() if "/" in fp_raw else datetime.strptime(fp_raw[:10], "%Y-%m-%d").date()
            if fecha_pago > fecha_vto:
                motivos.append(f"[TEMPORAL] Presentacion o pago extemporaneo: pagado el {fecha_pago.strftime('%d/%m/%Y')} posterior al vencimiento {fecha_vto.strftime('%d/%m/%Y')}.")
        except (ValueError, TypeError):
            pass

    cuit_dj = str(row.get("cuit_escribano", "")).strip()
    if cuit_dj and cuit_dj != "No encontrado":
        partes = cuit_dj.split("-")
        dni_extraido = partes[1].strip() if len(partes) == 3 else re.sub(r"\D", "", cuit_dj)[2:-1]
        dni_limpio = dni_extraido.lstrip("0")

        esc_match = [e for e in escribanos if str(e.get("dni", "")).strip() == dni_limpio]

        if esc_match:
            fecha_hab_raw = esc_match[0].get("fechaHabilitacion")
            if fecha_hab_raw:
                try:
                    if isinstance(fecha_hab_raw, str):
                        fecha_hab = datetime.strptime(fecha_hab_raw[:10], "%Y-%m-%d").date()
                    else:
                        fecha_hab = datetime.strptime(str(fecha_hab_raw)[:10], "%Y-%m-%d").date()
                    if fecha_acto < fecha_hab:
                        motivos.append(
                            f"[TEMPORAL] El acto ({fecha_acto_str}) es anterior a la fecha de habilitacion del escribano ({fecha_hab.strftime('%d/%m/%Y')})."
                        )
                except Exception:
                    pass

    return motivos


def validar_aranceles_con_fuzzy(row, aranceles):
    if not aranceles:
        return False, 0.0, "", "VERDE", []

    # ── Enriquecer con datos PLN si disponibles ──
    obs_pln = row.get("observaciones_pln", {})
    if obs_pln:
        intencion = obs_pln.get("intencion_juridica", {})
        if intencion.get("es_exencion_fiscal"):
            row["_pln_exencion_fiscal"] = True
            row["_pln_intencion"] = intencion.get("intencion_detectada")
        montos_moneda = obs_pln.get("montos_moneda_extranjera", [])
        if montos_moneda:
            row["_pln_montos_moneda_extranjera"] = montos_moneda
            row["_pln_total_en_pesos_moneda"] = obs_pln.get("total_en_pesos_moneda_extranjera", 0)
        multiplicadores = obs_pln.get("multiplicadores", {})
        if multiplicadores.get("cantidad_extraida", 0) > 0:
            row["_pln_cantidad_adicionales"] = multiplicadores["cantidad_extraida"]

    actos = row.get("actos_resumen", [])
    if not actos:
        actos_str = row.get("actos_resumen_str", "")
        if actos_str.strip():
            actos = []
            for acto in actos_str.split(" ; "):
                partes = acto.split("|")
                if len(partes) == 3:
                    actos.append({"codigo": partes[0].strip(), "descripcion": partes[1].strip(), "monto": float(partes[2])})
        else:
            return False, 0.0, "", "VERDE", []

    total_calculado_dec = Decimal("0")
    detalles_match = []
    detalles_arancel = []
    hay_sin_match = False
    sin_match_descripciones = []
    alertas_pln = []
    baja_confianza_fuzzy = []
    cantidad_actos = len(actos)

    # ── Primera pasada: actos normales ──
    subtotal_normal_dec = Decimal("0")
    indices_porcentaje = []

    es_exencion_pln = bool(row.get("_pln_exencion_fiscal"))
    montos_moneda_pln = row.get("_pln_montos_moneda_extranjera") or []

    for idx, acto in enumerate(actos):
        codigo = acto.get("codigo", "")
        descripcion = acto.get("descripcion", "")
        monto_acto = float(acto.get("monto", 0))

        # Si el acto viene con monto 0 o igual al monto nominal en divisa extranjera y PLN extrajo su equivalente en ARS
        if montos_moneda_pln and monto_acto >= 0:
            for mm in montos_moneda_pln:
                m_orig = float(mm.get("monto_numerico") or 0)
                m_pesos = float(mm.get("monto_en_pesos") or 0)
                if m_orig > 0 and m_pesos > 0 and (monto_acto == 0 or abs(monto_acto - m_orig) <= 0.01):
                    monto_acto = m_pesos
                    alertas_pln.append(
                        f"[ARANCEL] Base imponible normalizada desde divisa ({mm.get('moneda')} {m_orig:,.2f} -> ${m_pesos:,.2f} ARS)."
                    )
                    break

        arancel_bd, score = fuzzy_match_arancel(descripcion, aranceles)

        # ── Intentar mejorar match con información PLN ──
        if arancel_bd is None and obs_pln:
            intencion = obs_pln.get("intencion_juridica", {})
            intencion_cat = intencion.get("intencion_detectada")
            if intencion_cat:
                for a in aranceles:
                    desc_bd = str(a.get("descripcion", "")).lower()
                    if intencion_cat.lower().replace("_", " ") in desc_bd:
                        arancel_bd = a
                        score = 0.75
                        break

        if arancel_bd is not None:
            if score < FUZZY_AUTO_THRESHOLD:
                baja_confianza_fuzzy.append(f"{codigo}: {descripcion} ({score:.0%})")

            # Si PLN detectó exención fiscal y el escribano pagó 0 (o existe regla EXENTO), aplicar monto 0 para seleccionar regla EXENTO
            monto_para_regla = 0.0 if (es_exencion_pln and float(row.get("arancel_tip", 0.0)) <= 0.01) else monto_acto
            regla = seleccionar_regla(arancel_bd, monto_para_regla, cantidad_actos)
            params = regla or arancel_bd
            tc = params.get("tipoCalculo", "NORMAL")

            if tc == "PORCENTAJE_SOBRE_TOTAL":
                indices_porcentaje.append(idx)
                detalles_arancel.append({
                    "codigo": codigo,
                    "descripcion": descripcion,
                    "monto": monto_acto,
                    "arancelCalculado": 0.0,
                    "arancelId": arancel_bd.get("id"),
                    "arancelCodigo": arancel_bd.get("codigoRenta"),
                    "score": score,
                    "tipoCalculo": "PORCENTAJE_SOBRE_TOTAL",
                })
            else:
                if regla and regla.get("tipo") == "EXENTO":
                    honorario = 0.0
                elif es_exencion_pln and float(row.get("arancel_tip", 0.0)) <= 0.01:
                    honorario = 0.0
                else:
                    honorario = calcular_honorario_con_regla(monto_acto, arancel_bd, cantidad_actos)
                subtotal_normal_dec += _to_dec(honorario)
                detalles_match.append(f"{codigo}: {descripcion} -> ${honorario:,.2f} (confianza: {score:.0%})")
                detalles_arancel.append({
                    "codigo": codigo,
                    "descripcion": descripcion,
                    "monto": monto_acto,
                    "arancelCalculado": honorario,
                    "arancelId": arancel_bd.get("id"),
                    "arancelCodigo": arancel_bd.get("codigoRenta"),
                    "score": score,
                })
        else:
            hay_sin_match = True
            sin_match_descripciones.append(f"{codigo}: {descripcion}")
            detalles_match.append(f"{codigo}: {descripcion} -> SIN MATCH (monto: ${monto_acto:,.2f})")
            detalles_arancel.append({
                "codigo": codigo,
                "descripcion": descripcion,
                "monto": monto_acto,
                "arancelCalculado": 0.0,
                "arancelId": None,
                "arancelCodigo": None,
                "score": 0.0,
            })

    # ── Segunda pasada: actos PORCENTAJE_SOBRE_TOTAL ──
    subtotal_normal = _round2(subtotal_normal_dec)
    for idx in indices_porcentaje:
        detalle = detalles_arancel[idx]
        acto = actos[idx]
        codigo = acto.get("codigo", "")
        descripcion = acto.get("descripcion", "")
        monto_acto = float(acto.get("monto", 0))
        arancel_bd, score = fuzzy_match_arancel(descripcion, aranceles)

        if arancel_bd is not None:
            regla = seleccionar_regla(arancel_bd, monto_acto, cantidad_actos)
            params = regla or arancel_bd
            d_p3 = _to_dec(params.get("porcentaje3", 0))
            honorario = _round2(subtotal_normal_dec * (d_p3 / Decimal("100"))) if d_p3 > 0 else 0.0
            detalle["arancelCalculado"] = honorario
            detalles_match.append(f"{codigo}: {descripcion} -> ${honorario:,.2f} ({float(d_p3)}% sobre ${subtotal_normal:,.2f})")

    total_calculado_dec = subtotal_normal_dec + sum(
        (_to_dec(d["arancelCalculado"]) for d in detalles_arancel if d.get("tipoCalculo") == "PORCENTAJE_SOBRE_TOTAL"),
        Decimal("0"),
    )
    total_calculado = _round2(total_calculado_dec)

    d_pagado = _to_dec(row.get("arancel_tip", 0.0))
    d_hon_fact = _to_dec(row.get("hon_fact") or 0.0)
    arancel_pagado = _round2(d_pagado)
    hon_fact = _round2(d_hon_fact)
    d_diferencia = d_pagado - total_calculado_dec

    # Tolerancia de redondeo estricta (epsilon = 0.01 ARS según TC-UT-06)
    if abs(d_diferencia) <= EPSILON:
        d_diferencia = Decimal("0")
    diferencia = _round2(d_diferencia)

    nivel_riesgo = "VERDE"
    msg_ara = ""

    # ── Arancel sin match en BD → ROJO inmediato ──
    if hay_sin_match:
        nivel_riesgo = "ROJO"
        msg_ara = f"[ARANCEL] Arancel(es) no cargado(s) en la Base de Datos: {'; '.join(sin_match_descripciones)}."
        return True, total_calculado, msg_ara, nivel_riesgo, detalles_arancel

    # ── Evaluar diferencias de cotización declaradas por escribano vs BNA (PLN Eje 2) ──
    alerta_cotiz_nivel = None
    alerta_cotiz_msg = ""
    for mm in montos_moneda_pln:
        dif_pct = mm.get("diferencia_porcentual")
        if dif_pct is not None:
            abs_dif = abs(float(dif_pct))
            if abs_dif > 5.0:
                alerta_cotiz_nivel = "ROJO"
                alerta_cotiz_msg = (
                    f"[ARANCEL] Inconsistencia CRITICA en cotizacion de divisa ({mm.get('moneda')}): "
                    f"Escribano ${mm.get('cotizacion_escribano'):,.2f} vs BNA ${mm.get('cotizacion_bna'):,.2f} ({dif_pct:+.2f}%)."
                )
                break
            elif abs_dif > 1.0 and alerta_cotiz_nivel != "ROJO":
                alerta_cotiz_nivel = "AMARILLO"
                alerta_cotiz_msg = (
                    f"[ARANCEL] Inconsistencia MODERADA en cotizacion de divisa ({mm.get('moneda')}): "
                    f"Escribano ${mm.get('cotizacion_escribano'):,.2f} vs BNA ${mm.get('cotizacion_bna'):,.2f} ({dif_pct:+.2f}%)."
                )

    # ── Regla Hon. Fact. == Arancel TIP → válido (VERDE) salvo alerta crítica PLN / fuzzy baja ──
    if hon_fact > 0 and abs(d_hon_fact - d_pagado) <= EPSILON:
        if alerta_cotiz_nivel == "ROJO":
            return True, total_calculado, alerta_cotiz_msg, "ROJO", detalles_arancel
        return False, total_calculado, "", "VERDE", detalles_arancel

    if d_diferencia > 0 and total_calculado_dec > 0:
        explicacion_adicionales = False
        cantidad_adicionales = 0
        idx_arancel_con_adicional = -1

        # ── Usar cantidad de adicionales del PLN si está disponible ──
        pln_cant_adic = row.get("_pln_cantidad_adicionales", 0)
        if pln_cant_adic > 0:
            for i, detalle in enumerate(detalles_arancel):
                arancel_id = detalle.get("arancelId")
                if arancel_id:
                    arancel_match = [a for a in aranceles if a.get("id") == arancel_id]
                    if arancel_match:
                        a = arancel_match[0]
                        monto_acto = detalle.get("monto", 0)
                        regla = seleccionar_regla(a, monto_acto, cantidad_actos)
                        adicional = _to_dec(regla.get("adicional") if regla else a.get("adicional"))
                        if adicional > 0:
                            cantidad_adicionales = pln_cant_adic
                            explicacion_adicionales = True
                            idx_arancel_con_adicional = i
                            break

        if not explicacion_adicionales:
            for i, detalle in enumerate(detalles_arancel):
                arancel_id = detalle.get("arancelId")
                if arancel_id:
                    arancel_match = [a for a in aranceles if a.get("id") == arancel_id]
                    if arancel_match:
                        a = arancel_match[0]
                        monto_acto = detalle.get("monto", 0)
                        regla = seleccionar_regla(a, monto_acto, cantidad_actos)
                        adicional = _to_dec(regla.get("adicional") if regla else a.get("adicional"))
                        if adicional > 0 and (d_diferencia % adicional) == 0:
                            cantidad_adicionales = int(d_diferencia / adicional)
                            explicacion_adicionales = True
                            idx_arancel_con_adicional = i
                            break

        if explicacion_adicionales:
            detalle = detalles_arancel[idx_arancel_con_adicional]
            arancel_match = [a for a in aranceles if a.get("id") == detalle["arancelId"]][0]
            monto_acto = detalle["monto"]
            honorario_base_acto = _to_dec(detalle["arancelCalculado"])
            honorario_con_adicionales = calcular_honorario_con_regla(monto_acto, arancel_match, cantidad_actos, cantidad_adicionales)
            incremento = _to_dec(honorario_con_adicionales) - honorario_base_acto
            d_total_con_adicionales = total_calculado_dec + incremento
            total_con_adicionales = _round2(d_total_con_adicionales)

            if abs(d_total_con_adicionales - d_pagado) <= EPSILON:
                detalle["arancelCalculado"] = honorario_con_adicionales
                total_calculado = total_con_adicionales
                total_calculado_dec = d_total_con_adicionales
                nivel_riesgo = "VERDE"
                msg_ara = f"[ARANCEL] Coincidencia exacta con {cantidad_adicionales} adicionales: Declarado ${arancel_pagado:,.2f} = Calculado ${total_calculado:,.2f}"
            elif d_total_con_adicionales > d_pagado:
                nivel_riesgo = "AMARILLO"
                msg_ara = f"[ARANCEL] Adicionales exceden el declarado: base ${total_calculado:,.2f}, con {cantidad_adicionales} adicionales seria ${total_con_adicionales:,.2f}. Se mantiene honorario base. Detalles: {'; '.join(detalles_match)}"
            else:
                detalle["arancelCalculado"] = honorario_con_adicionales
                total_calculado = total_con_adicionales
                total_calculado_dec = d_total_con_adicionales
                nivel_riesgo = "AMARILLO"
                msg_ara = f"[ARANCEL] Parcialmente explicado por {cantidad_adicionales} adicionales: Declarado ${arancel_pagado:,.2f}, Calculado ${total_calculado:,.2f}. Diferencia remanente: ${arancel_pagado - total_calculado:,.2f}. Detalles: {'; '.join(detalles_match)}"
        else:
            porcentaje_diff = float((d_diferencia / total_calculado_dec) * Decimal("100"))
            if porcentaje_diff > 5:
                nivel_riesgo = "ROJO"
                msg_ara = f"[ARANCEL] Inconsistencia CRITICA en Arancel (excede {porcentaje_diff:.1f}% sin explicacion): Declarado ${arancel_pagado:,.2f} vs Calculado ${total_calculado:,.2f}. Diferencia: ${diferencia:,.2f}. Detalles: {'; '.join(detalles_match)}"
            elif porcentaje_diff >= 1:
                nivel_riesgo = "AMARILLO"
                msg_ara = f"[ARANCEL] Inconsistencia MODERADA en Arancel (excede {porcentaje_diff:.1f}% sin explicacion): Declarado ${arancel_pagado:,.2f} vs Calculado ${total_calculado:,.2f}. Diferencia: ${diferencia:,.2f}. Detalles: {'; '.join(detalles_match)}"

    elif d_diferencia < 0 and total_calculado_dec > 0:
        porcentaje_diff = float((abs(d_diferencia) / total_calculado_dec) * Decimal("100"))
        if porcentaje_diff > 5:
            nivel_riesgo = "ROJO"
            msg_ara = f"[ARANCEL] Inconsistencia CRITICA en Arancel (diferencia {porcentaje_diff:.1f}%): El PDF declara ${arancel_pagado:,.2f}, pero el calculo teorico es ${total_calculado:,.2f}. Diferencia: ${abs(diferencia):,.2f}. Detalles: {'; '.join(detalles_match)}"
        elif porcentaje_diff >= 1:
            nivel_riesgo = "AMARILLO"
            msg_ara = f"[ARANCEL] Inconsistencia MODERADA en Arancel (diferencia {porcentaje_diff:.1f}%): Declarado ${arancel_pagado:,.2f} vs Calculado ${total_calculado:,.2f}. Diferencia: ${abs(diferencia):,.2f}. Detalles: {'; '.join(detalles_match)}"

    elif d_diferencia > 0 and total_calculado_dec == 0:
        nivel_riesgo = "AMARILLO"
        msg_ara = f"[ARANCEL] Sobre-aporte sin base imponible calculada: El PDF declara ${arancel_pagado:,.2f}, pero el calculo teorico es $0.00. Detalles: {'; '.join(detalles_match)}"

    if nivel_riesgo == "VERDE" and d_diferencia > 0 and total_calculado_dec > 0:
        ya_explicado = False
        for detalle in detalles_arancel:
            arancel_id = detalle.get("arancelId")
            if arancel_id:
                arancel_match = [a for a in aranceles if a.get("id") == arancel_id]
                if arancel_match:
                    a = arancel_match[0]
                    monto_acto = detalle.get("monto", 0)
                    regla = seleccionar_regla(a, monto_acto, cantidad_actos)
                    adicional = _to_dec(regla.get("adicional") if regla else a.get("adicional"))
                    if adicional > 0 and (d_diferencia % adicional) == 0:
                        ya_explicado = True
                    break
        if not ya_explicado:
            nivel_riesgo = "AMARILLO"
            msg_ara = f"[ARANCEL] Sobre-aporte detectado: El PDF declara ${arancel_pagado:,.2f}, pero el calculo teorico es ${total_calculado:,.2f}. Diferencia a favor: ${diferencia:,.2f}. Detalles: {'; '.join(detalles_match)}"

    # Aplicar advertencia de similitud fuzzy (70%-84% -> AMARILLO precautorio)
    if baja_confianza_fuzzy and nivel_riesgo == "VERDE":
        nivel_riesgo = "AMARILLO"
        msg_fuzzy = f"[ARANCEL] Coincidencia semantica moderada (< 85%): {'; '.join(baja_confianza_fuzzy)}. Requiere verificacion manual."
        msg_ara = f"{msg_ara} | {msg_fuzzy}" if msg_ara else msg_fuzzy

    # Aplicar alerta de cotización de divisa del PLN
    if alerta_cotiz_nivel == "ROJO":
        nivel_riesgo = "ROJO"
        msg_ara = f"{msg_ara} | {alerta_cotiz_msg}" if msg_ara else alerta_cotiz_msg
    elif alerta_cotiz_nivel == "AMARILLO" and nivel_riesgo == "VERDE":
        nivel_riesgo = "AMARILLO"
        msg_ara = f"{msg_ara} | {alerta_cotiz_msg}" if msg_ara else alerta_cotiz_msg

    # Si hubo exención detectada en PLN con monto pagado 0, dejar trazabilidad en amarillo si no hubo regla EXENTO explícita
    if es_exencion_pln and nivel_riesgo == "VERDE" and arancel_pagado <= 0.01:
        msg_ex = "[ARANCEL] Exencion fiscal detectada en observaciones (validar respaldo normativo)."
        nivel_riesgo = "AMARILLO"
        msg_ara = f"{msg_ara} | {msg_ex}" if msg_ara else msg_ex

    hay_error = nivel_riesgo in ("ROJO", "AMARILLO")
    return hay_error, total_calculado, msg_ara, nivel_riesgo, detalles_arancel


def procesar_y_validar_datos(lista_datos_extraidos):
    print("Obteniendo datos de referencia desde Next.js API via Prisma...")
    escribanos = fetch_escribanos()
    aranceles = fetch_aranceles()
    print(f"Datos obtenidos: {len(escribanos)} escribanos, {len(aranceles)} aranceles")

    claves_lote = set()
    resultados = []
    for row in lista_datos_extraidos:
        err_id, msg_id = validar_identidad(row, escribanos)
        motivos_temp = validar_temporalidad(row, escribanos)

        nro_registro = int(row.get("nro_registro", 0))
        fecha_acto_str = row.get("fecha_acto", "")
        try:
            anio_acto = int(fecha_acto_str.split("/")[-1]) if fecha_acto_str and "/" in fecha_acto_str else None
        except (ValueError, IndexError):
            anio_acto = None

        err_dup, msg_dup = (False, "")
        numerodj = row.get("nro_escritura")
        codigodj = row.get("codigo_dj")
        if nro_registro and anio_acto and numerodj and codigodj:
            clave_lote = (nro_registro, anio_acto, numerodj, codigodj)
            if clave_lote in claves_lote:
                err_dup = True
                msg_dup = f"[DUPLICIDAD] Declaracion duplicada en el mismo lote (Registro {nro_registro}, año {anio_acto}, DJ N° {numerodj}, Codigo {codigodj})."
            else:
                claves_lote.add(clave_lote)
                err_dup, msg_dup = check_duplicado(nro_registro, anio_acto, numerodj, codigodj)
                if err_dup and not msg_dup.startswith("[DUPLICIDAD]"):
                    msg_dup = f"[DUPLICIDAD] {msg_dup}"

        err_ara, calc_ara, msg_ara, nivel_riesgo, detalles_arancel = validar_aranceles_con_fuzzy(row, aranceles)

        motivos = []
        if err_id:
            motivos.append(msg_id)
            nivel_riesgo = "ROJO"
        if motivos_temp:
            motivos.extend(motivos_temp)
            nivel_riesgo = "ROJO"
        if err_dup:
            motivos.append(msg_dup)
            nivel_riesgo = "ROJO"
        if err_ara:
            motivos.append(msg_ara)

        hay_errores = err_id or len(motivos_temp) > 0 or err_dup or err_ara
        prioridad = "ALTA" if hay_errores else "BAJA"
        estado = "PENDIENTE_REVISION" if hay_errores else "APROBADA_AUTO"

        row["prioridad"] = prioridad
        row["nivelRiesgo"] = nivel_riesgo
        row["motivos_riesgo"] = " | ".join(motivos) if motivos else "Validacion Exitosa"
        row["nombre_oficial"] = msg_id if not err_id else "Desconocido"
        row["arancel_calculado"] = calc_ara
        row["estado"] = estado
        row["detalles_arancel"] = detalles_arancel
        row["fecha_vto"] = row.get("fecha_vto", "No encontrado")
        row["tipo_pago"] = row.get("tipo_pago", "Banco")
        row["anio"] = row.get("anio", 2026)

        resultados.append(row)

    print("Resultados de Validacion calculados exitosamente.")
    return resultados
