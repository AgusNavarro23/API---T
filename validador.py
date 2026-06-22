import os
import re
from datetime import datetime, date
from sqlalchemy import create_engine, text
from dotenv import load_dotenv


load_dotenv()
DB_URL = os.getenv("DATABASE_URL")

if DB_URL and DB_URL.startswith("postgres://"):
    DB_URL = DB_URL.replace("postgres://", "postgresql://", 1)

engine = create_engine(DB_URL)


def obtener_datos_bd():
    try:
        print("\n=== INFO DE CONEXION BD ===")
        print(f"Host: {engine.url.host}")
        print(f"Database: {engine.url.database}")
        print("===========================\n")
    except Exception as e:
        print("No se pudo parsear la URL para el log:", e)

    query_escribanos = """
        SELECT e.*, r.numero as registro_numero 
        FROM "Escribano" e
        INNER JOIN "Registro" r ON e."registroId" = r.numero
    """
    df_escribanos = None
    df_aranceles = None

    try:
        import pandas as pd
        df_escribanos = pd.read_sql_query(query_escribanos, engine)
        df_aranceles = pd.read_sql_query('SELECT * FROM "Arancel"', engine)

        if "codigoRenta" in df_aranceles.columns and "descripcion" in df_aranceles.columns:
            df_aranceles["codigoRenta_clean"] = df_aranceles["codigoRenta"].astype(str).str.strip().str.lower()
            df_aranceles["descripcion_clean"] = df_aranceles["descripcion"].astype(str).str.strip().str.lower()
    except Exception as e:
        print(f"Error al obtener datos de BD: {e}")

    return df_escribanos, df_aranceles


def calcular_honorario(monto, arancel, cantidad_adicionales=0):
    if not arancel:
        return 0.0
    honorario = 0.0

    maximo = float(arancel.get("maximo") or 0.0)
    minimo = float(arancel.get("minimo") or 0.0)
    porcentaje1 = float(arancel.get("porcentaje1") or 0.0)
    porcentaje2 = float(arancel.get("porcentaje2") or 0.0)
    porcentaje3 = float(arancel.get("porcentaje3") or 0.0)
    adicional = float(arancel.get("adicional") or 0.0)
    monto_fijo = float(arancel.get("monto") or 0.0)

    if maximo > 0 and monto > maximo:
        base_fija = (maximo * (porcentaje1 / 100.0)) if porcentaje1 > 0 else minimo
        excedente = monto - maximo
        calculo_excedente = (excedente * (porcentaje2 / 100.0)) if porcentaje2 > 0 else 0.0
        honorario = base_fija + calculo_excedente
    else:
        honorario = (monto * (porcentaje1 / 100.0)) if porcentaje1 > 0 else 0.0

    if minimo > 0 and honorario < minimo:
        honorario = minimo

    if cantidad_adicionales > 0:
        extra_por_adicional = adicional * cantidad_adicionales
        honorario += monto_fijo + extra_por_adicional

    if porcentaje3 > 0:
        honorario += (porcentaje3 / 100.0) * honorario

    return honorario


def fuzzy_match_arancel(descripcion, df_aranceles, umbral=0.65):
    """
    Fuzzy Matching: busca el arancel que mejor coincida con la descripcion
    usando similitud de cadenas.
    """
    from difflib import SequenceMatcher

    desc_lower = descripcion.lower().strip()
    mejor_match = None
    mejor_score = 0.0

    for _, arancel in df_aranceles.iterrows():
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


def validar_identidad(row, df_padron):
    reg_dj = str(row["nro_registro"]).strip()
    cuit_dj = str(row["cuit_escribano"]).strip()
    partes = cuit_dj.split("-")
    dni_extraido = partes[1].strip() if len(partes) == 3 else re.sub(r"\D", "", cuit_dj)[2:-1]
    dni_limpio = dni_extraido.lstrip("0")

    df_padron["registro_numero_str"] = df_padron["registro_numero"].astype(str).str.strip()

    esc_reg = df_padron[df_padron["registro_numero_str"] == reg_dj]

    if esc_reg.empty:
        return True, f"El Registro N° {reg_dj} declarado en el documento no existe en la Base de Datos."

    match = esc_reg[esc_reg["dni"] == dni_limpio]
    if not match.empty:
        return False, match.iloc[0]["nombre"]

    dnis_autorizados = ", ".join(esc_reg["dni"].tolist())
    msg = f"Identidad no autorizada: El DNI ({dni_limpio}) extraído del PDF no coincide con los Escribanos autorizados para el Registro {reg_dj} (DNI Esperados: {dnis_autorizados})."
    return True, msg


def validar_temporalidad(row, df_padron):
    """
    Validacion Temporal: rechazar fechas futuras o anteriores a la habilitacion.
    Detectar morosidad.
    """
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

    # Verificar fecha de habilitacion del escribano
    cuit_dj = str(row.get("cuit_escribano", "")).strip()
    if cuit_dj and cuit_dj != "No encontrado":
        partes = cuit_dj.split("-")
        dni_extraido = partes[1].strip() if len(partes) == 3 else re.sub(r"\D", "", cuit_dj)[2:-1]
        dni_limpio = dni_extraido.lstrip("0")

        df_padron["dni_str"] = df_padron["dni"].astype(str).str.strip()
        esc_match = df_padron[df_padron["dni_str"] == dni_limpio]

        if not esc_match.empty:
            fecha_hab_raw = esc_match.iloc[0].get("fechaHabilitacion")
            if fecha_hab_raw:
                try:
                    fecha_hab = fecha_hab_raw.date() if hasattr(fecha_hab_raw, "date") else datetime.strptime(str(fecha_hab_raw), "%Y-%m-%d").date()
                    if fecha_acto < fecha_hab:
                        motivos.append(
                            f"El acto ({fecha_acto_str}) es anterior a la fecha de habilitacion del escribano ({fecha_hab.strftime('%d/%m/%Y')})."
                        )
                except Exception:
                    pass

    return motivos


def validar_duplicidad(row):
    """
    Duplicidad: verificar si (Registro + Año) ya existe en DeclaracionJurada.
    """
    nro_registro = str(row.get("nro_registro", "")).strip()
    fecha_acto_str = row.get("fecha_acto", "")

    try:
        anio_acto = int(fecha_acto_str.split("/")[-1]) if fecha_acto_str and "/" in fecha_acto_str else None
    except (ValueError, IndexError):
        return False, ""

    if not nro_registro or not anio_acto:
        return False, ""

    try:
        with engine.connect() as conn:
            result = conn.execute(
                text(
                    'SELECT COUNT(*) FROM "DeclaracionJurada" WHERE "registroId" = :reg AND "anio" = :anio'
                ),
                {"reg": nro_registro, "anio": anio_acto},
            )
            count = result.scalar()
            if count > 0:
                return True, f"Posible duplicidad: ya existen {count} declaracion(es) para el Registro {nro_registro} en el año {anio_acto}."
    except Exception as e:
        print(f"Error al verificar duplicidad: {e}")

    return False, ""


def validar_aranceles_con_fuzzy(row, df_ara):
    if df_ara is None or df_ara.empty:
        return False, 0.0, "", "VERDE", []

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

    for acto in actos:
        codigo = acto.get("codigo", "")
        descripcion = acto.get("descripcion", "")
        monto_acto = float(acto.get("monto", 0))

        arancel_bd, score = fuzzy_match_arancel(descripcion, df_ara)

        if arancel_bd is not None:
            arancel_dict = arancel_bd.to_dict()
            honorario = calcular_honorario(monto_acto, arancel_dict)
            total_calculado += honorario
            detalles_match.append(f"{codigo}: {descripcion} -> ${honorario:,.2f} (confianza: {score:.0%})")
            detalles_arancel.append({
                "codigo": codigo,
                "descripcion": descripcion,
                "monto": monto_acto,
                "arancelCalculado": honorario,
                "arancelId": arancel_dict.get("id"),
                "arancelCodigo": arancel_dict.get("codigoRenta"),
                "score": score,
            })
        else:
            detalles_match.append(f"{codigo}: {descripcion} -> SIN MATCH (monto: ${monto_acto:,.2f})")

    arancel_pagado = float(row.get("arancel_tip", 0.0))
    diferencia = arancel_pagado - total_calculado

    nivel_riesgo = "VERDE"
    msg_ara = ""

    if diferencia > 0 and total_calculado > 0:
        explicacion_adicionales = False
        cantidad_adicionales = 0

        for detalle in detalles_arancel:
            arancel_id = detalle.get("arancelId")
            if arancel_id:
                arancel_match = df_ara[df_ara["id"] == arancel_id]
                if not arancel_match.empty:
                    adicional = float(arancel_match.iloc[0].get("adicional") or 0.0)
                    if adicional > 0 and diferencia % adicional == 0:
                        cantidad_adicionales = int(diferencia / adicional)
                        explicacion_adicionales = True
                        break

        if explicacion_adicionales:
            nivel_riesgo = "VERDE"
            msg_ara = f"Diferencia explicada por {cantidad_adicionales} adicionales: Declarado ${arancel_pagado:,.2f}, base ${total_calculado:,.2f}, adicionales ${diferencia:,.2f}"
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
                arancel_match = df_ara[df_ara["id"] == arancel_id]
                if not arancel_match.empty:
                    adicional = float(arancel_match.iloc[0].get("adicional") or 0.0)
                    if adicional > 0 and diferencia % adicional == 0:
                        ya_explicado = True
                    break
        if not ya_explicado:
            nivel_riesgo = "AMARILLO"
            msg_ara = f"Sobre-aporte detectado: El PDF declara ${arancel_pagado:,.2f}, pero el calculo teorico es ${total_calculado:,.2f}. Diferencia a favor: ${diferencia:,.2f}. Detalles: {'; '.join(detalles_match)}"

    hay_error = nivel_riesgo in ("ROJO", "AMARILLO")
    return hay_error, total_calculado, msg_ara, nivel_riesgo, detalles_arancel


def persistir_en_bd(resultado):
    import uuid
    import json
    try:
        nuevo_id = f"cuid-{uuid.uuid4().hex[:16]}"
        detalles_json = json.dumps(resultado.get("detalles_arancel", [])) if resultado.get("detalles_arancel") else None
        with engine.connect() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO "DeclaracionVerificar" (
                        "id", "archivoOrigen", "nro_registro", "cuit_escribano", "nombre_oficial",
                        "fecha_acto", "arancel_tip", "arancel_calculado", "total_general",
                        "prioridad", "nivelRiesgo", "motivos_riesgo", "estado", "detalles_arancel"
                    ) VALUES (
                        :id, :archivo, :registro, :cuit, :nombre, :fecha, :tip, :calculado,
                        :total, :prioridad, :nivel, :motivos, :estado, :detalles
                    )
                    """
                ),
                {
                    "id": nuevo_id,
                    "archivo": resultado.get("archivo_origen", ""),
                    "registro": int(resultado.get("nro_registro", 0)),
                    "cuit": resultado.get("cuit_escribano", ""),
                    "nombre": resultado.get("nombre_oficial", "Desconocido"),
                    "fecha": resultado.get("fecha_acto", ""),
                    "tip": float(resultado.get("arancel_tip", 0.0)),
                    "calculado": float(resultado.get("arancel_calculado", 0.0)),
                    "total": float(resultado.get("total_general", 0.0)),
                    "prioridad": resultado.get("prioridad", "BAJA"),
                    "nivel": resultado.get("nivelRiesgo", "VERDE"),
                    "motivos": resultado.get("motivos_riesgo", ""),
                    "estado": resultado.get("estado", "PENDIENTE_REVISION"),
                    "detalles": detalles_json,
                },
            )
            conn.commit()
            return True
    except Exception as e:
        print(f"Error al persistir en BD: {e}")
        return False


def procesar_y_validar_datos(lista_datos_extraidos):
    import pandas as pd

    df_dj = pd.DataFrame(lista_datos_extraidos)
    df_esc, df_ara = obtener_datos_bd()

    resultados = []
    for _, row in df_dj.iterrows():
        dict_row = row.to_dict()

        err_id, msg_id = validar_identidad(dict_row, df_esc)

        motivos_temp = validar_temporalidad(dict_row, df_esc)

        err_dup, msg_dup = validar_duplicidad(dict_row)

        err_ara, calc_ara, msg_ara, nivel_riesgo, detalles_arancel = validar_aranceles_con_fuzzy(dict_row, df_ara)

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

        dict_row["prioridad"] = prioridad
        dict_row["nivelRiesgo"] = nivel_riesgo
        dict_row["motivos_riesgo"] = " | ".join(motivos) if motivos else "Validacion Exitosa"
        dict_row["nombre_oficial"] = msg_id if not err_id else "Desconocido"
        dict_row["arancel_calculado"] = calc_ara
        dict_row["estado"] = estado
        dict_row["detalles_arancel"] = detalles_arancel
        dict_row["fecha_vto"] = dict_row.get("fecha_vto", "No encontrado")
        dict_row["tipo_pago"] = dict_row.get("tipo_pago", "Banco")
        dict_row["anio"] = dict_row.get("anio", 2026)

        resultados.append(dict_row)

    print("Resultados de Validacion calculados exitosamente.")
    return resultados
