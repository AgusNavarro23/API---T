import os
import re
import json
import uuid
from datetime import datetime, date
from difflib import SequenceMatcher
import httpx
from dotenv import load_dotenv

load_dotenv()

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
    """Logica base de calculo de honorario con parametros individuales."""
    honorario = 0.0

    if maximo > 0 and monto > maximo and porcentaje2 > 0:
        base_fija = (maximo * (porcentaje1 / 100.0)) if porcentaje1 > 0 else minimo
        excedente = monto - maximo
        calculo_excedente = (excedente * (porcentaje2 / 100.0)) if porcentaje2 > 0 else 0.0
        honorario = base_fija + calculo_excedente
    else:
        honorario = (monto * (porcentaje1 / 100.0)) if porcentaje1 > 0 else 0.0

    if minimo > 0 and honorario < minimo:
        honorario = minimo

    if cantidad_adicionales > 0:
        honorario += adicional * cantidad_adicionales

    if porcentaje3 > 0:
        honorario += (porcentaje3 / 100.0) * honorario

    return round(honorario, 2)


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


def validar_identidad(row, escribanos):
    reg_dj = str(row["nro_registro"]).strip()
    cuit_dj = str(row["cuit_escribano"]).strip()
    partes = cuit_dj.split("-")
    dni_extraido = partes[1].strip() if len(partes) == 3 else re.sub(r"\D", "", cuit_dj)[2:-1]
    dni_limpio = dni_extraido.lstrip("0")

    esc_reg = [e for e in escribanos if str(e.get("registro", {}).get("numero", "")).strip() == reg_dj]

    if not esc_reg:
        return True, f"El Registro N° {reg_dj} declarado en el documento no existe en la Base de Datos."

    match = [e for e in esc_reg if str(e.get("dni", "")).strip() == dni_limpio]
    if match:
        return False, match[0]["nombre"]

    dnis_autorizados = ", ".join([e.get("dni", "") for e in esc_reg])
    msg = f"Identidad no autorizada: El DNI ({dni_limpio}) extraído del PDF no coincide con los Escribanos autorizados para el Registro {reg_dj} (DNI Esperados: {dnis_autorizados})."
    return True, msg


def validar_temporalidad(row, escribanos):
    motivos = []
    fecha_acto_str = row.get("fecha_acto", "")

    try:
        fecha_acto = datetime.strptime(fecha_acto_str, "%d/%m/%Y").date()
    except (ValueError, TypeError):
        motivos.append(f"Fecha de acto invalida o no encontrada: '{fecha_acto_str}'.")
        return motivos

    hoy = date.today()
    if fecha_acto > hoy:
        motivos.append(f"Fecha futura detectada: {fecha_acto_str}. La fecha del acto no puede ser posterior a la fecha actual.")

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
                            f"El acto ({fecha_acto_str}) es anterior a la fecha de habilitacion del escribano ({fecha_hab.strftime('%d/%m/%Y')})."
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

    total_calculado = 0.0
    detalles_match = []
    detalles_arancel = []
    hay_sin_match = False
    sin_match_descripciones = []
    cantidad_actos = len(actos)

    # ── Primera pasada: actos normales ──
    subtotal_normal = 0.0
    indices_porcentaje = []

    for idx, acto in enumerate(actos):
        codigo = acto.get("codigo", "")
        descripcion = acto.get("descripcion", "")
        monto_acto = float(acto.get("monto", 0))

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
            regla = seleccionar_regla(arancel_bd, monto_acto, cantidad_actos)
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
                honorario = calcular_honorario_con_regla(monto_acto, arancel_bd, cantidad_actos)
                subtotal_normal += honorario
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
            porcentaje3 = params.get("porcentaje3", 0)
            honorario = subtotal_normal * (porcentaje3 / 100.0) if porcentaje3 > 0 else 0.0
            detalle["arancelCalculado"] = honorario
            detalles_match.append(f"{codigo}: {descripcion} -> ${honorario:,.2f} ({porcentaje3}% sobre ${subtotal_normal:,.2f})")

    total_calculado = subtotal_normal + sum(
        d["arancelCalculado"] for d in detalles_arancel if d.get("tipoCalculo") == "PORCENTAJE_SOBRE_TOTAL"
    )

    arancel_pagado = float(row.get("arancel_tip", 0.0))
    hon_fact = float(row.get("hon_fact") or 0.0)
    diferencia = arancel_pagado - total_calculado

    # Tolerancia de redondeo: diferencia <= 0.1 se considera cero
    if abs(diferencia) <= 0.1:
        diferencia = 0.0

    nivel_riesgo = "VERDE"
    msg_ara = ""

    # ── Arancel sin match en BD → ROJO inmediato ──
    if hay_sin_match:
        nivel_riesgo = "ROJO"
        msg_ara = f"Arancel(es) no cargado(s) en la Base de Datos: {'; '.join(sin_match_descripciones)}."
        hay_error = True
        return hay_error, total_calculado, msg_ara, nivel_riesgo, detalles_arancel

    # ── Regla Hon. Fact. == Arancel TIP → válido (VERDE) omitiendo comparación contra cálculo teórico ──
    if hon_fact > 0 and abs(hon_fact - arancel_pagado) <= 0.1:
        return False, total_calculado, "", "VERDE", detalles_arancel

    if diferencia > 0 and total_calculado > 0:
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
                        adicional = float(regla.get("adicional") or 0.0) if regla else float(a.get("adicional") or 0.0)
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
                        adicional = float(regla.get("adicional") or 0.0) if regla else float(a.get("adicional") or 0.0)
                        if adicional > 0 and diferencia % adicional == 0:
                            cantidad_adicionales = int(diferencia / adicional)
                            explicacion_adicionales = True
                            idx_arancel_con_adicional = i
                            break

        if explicacion_adicionales:
            # Recalcular el total incluyendo los adicionales del acto correspondiente
            detalle = detalles_arancel[idx_arancel_con_adicional]
            arancel_match = [a for a in aranceles if a.get("id") == detalle["arancelId"]][0]
            monto_acto = detalle["monto"]
            honorario_base_acto = detalle["arancelCalculado"]
            honorario_con_adicionales = calcular_honorario_con_regla(monto_acto, arancel_match, cantidad_actos, cantidad_adicionales)
            incremento = honorario_con_adicionales - honorario_base_acto
            total_con_adicionales = total_calculado + incremento

            if total_con_adicionales == arancel_pagado:
                detalle["arancelCalculado"] = honorario_con_adicionales
                total_calculado = total_con_adicionales
                nivel_riesgo = "VERDE"
                msg_ara = f"Coincidencia exacta con {cantidad_adicionales} adicionales: Declarado ${arancel_pagado:,.2f} = Calculado ${total_calculado:,.2f}"
            elif total_con_adicionales > arancel_pagado:
                nivel_riesgo = "AMARILLO"
                msg_ara = f"Adicionales exceden el declarado: base ${total_calculado:,.2f}, con {cantidad_adicionales} adicionales seria ${total_con_adicionales:,.2f}. Se mantiene honorario base. Detalles: {'; '.join(detalles_match)}"
            else:
                detalle["arancelCalculado"] = honorario_con_adicionales
                total_calculado = total_con_adicionales
                nivel_riesgo = "AMARILLO"
                msg_ara = f"Parcialmente explicado por {cantidad_adicionales} adicionales: Declarado ${arancel_pagado:,.2f}, Calculado ${total_calculado:,.2f}. Diferencia remanente: ${arancel_pagado - total_calculado:,.2f}. Detalles: {'; '.join(detalles_match)}"
        else:
            porcentaje_diff = (diferencia / total_calculado) * 100
            if porcentaje_diff > 5:
                nivel_riesgo = "ROJO"
                msg_ara = f"Inconsistencia CRITICA en Arancel (excede {porcentaje_diff:.1f}% sin explicacion): Declarado ${arancel_pagado:,.2f} vs Calculado ${total_calculado:,.2f}. Diferencia: ${diferencia:,.2f}. Detalles: {'; '.join(detalles_match)}"
            elif porcentaje_diff > 1:
                nivel_riesgo = "AMARILLO"
                msg_ara = f"Inconsistencia MODERADA en Arancel (excede {porcentaje_diff:.1f}% sin explicacion): Declarado ${arancel_pagado:,.2f} vs Calculado ${total_calculado:,.2f}. Diferencia: ${diferencia:,.2f}. Detalles: {'; '.join(detalles_match)}"

    elif diferencia < 0 and total_calculado > 0:
        porcentaje_diff = (abs(diferencia) / total_calculado) * 100
        if porcentaje_diff > 5:
            nivel_riesgo = "ROJO"
            msg_ara = f"Inconsistencia CRITICA en Arancel (diferencia {porcentaje_diff:.1f}%): El PDF declara ${arancel_pagado:,.2f}, pero el calculo teorico es ${total_calculado:,.2f}. Diferencia: ${abs(diferencia):,.2f}. Detalles: {'; '.join(detalles_match)}"
        elif porcentaje_diff > 1:
            nivel_riesgo = "AMARILLO"
            msg_ara = f"Inconsistencia MODERADA en Arancel (diferencia {porcentaje_diff:.1f}%): Declarado ${arancel_pagado:,.2f} vs Calculado ${total_calculado:,.2f}. Diferencia: ${abs(diferencia):,.2f}. Detalles: {'; '.join(detalles_match)}"

    if nivel_riesgo == "VERDE" and diferencia > 0 and total_calculado > 0:
        ya_explicado = False
        for detalle in detalles_arancel:
            arancel_id = detalle.get("arancelId")
            if arancel_id:
                arancel_match = [a for a in aranceles if a.get("id") == arancel_id]
                if arancel_match:
                    a = arancel_match[0]
                    monto_acto = detalle.get("monto", 0)
                    regla = seleccionar_regla(a, monto_acto, cantidad_actos)
                    adicional = float(regla.get("adicional") or 0.0) if regla else float(a.get("adicional") or 0.0)
                    if adicional > 0 and diferencia % adicional == 0:
                        ya_explicado = True
                    break
        if not ya_explicado:
            nivel_riesgo = "AMARILLO"
            msg_ara = f"Sobre-aporte detectado: El PDF declara ${arancel_pagado:,.2f}, pero el calculo teorico es ${total_calculado:,.2f}. Diferencia a favor: ${diferencia:,.2f}. Detalles: {'; '.join(detalles_match)}"

    hay_error = nivel_riesgo in ("ROJO", "AMARILLO")
    return hay_error, total_calculado, msg_ara, nivel_riesgo, detalles_arancel


def procesar_y_validar_datos(lista_datos_extraidos):
    print("Obteniendo datos de referencia desde Next.js API via Prisma...")
    escribanos = fetch_escribanos()
    aranceles = fetch_aranceles()
    print(f"Datos obtenidos: {len(escribanos)} escribanos, {len(aranceles)} aranceles")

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
            err_dup, msg_dup = check_duplicado(nro_registro, anio_acto, numerodj, codigodj)

        err_ara, calc_ara, msg_ara, nivel_riesgo, detalles_arancel = validar_aranceles_con_fuzzy(row, aranceles)

        motivos = []
        if err_id:
            motivos.append(msg_id)
        motivos.extend(motivos_temp)
        if err_dup:
            motivos.append(msg_dup)
            if nivel_riesgo == "VERDE":
                nivel_riesgo = "AMARILLO"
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
