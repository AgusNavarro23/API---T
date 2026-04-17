import pandas as pd
import sqlite3
import re

DB_PATH = r"D:\Web\Colegio-Gesti-n\prisma\dev.db"  # Ruta a la base de datos de Next.js


def obtener_datos_bd():
    conn = sqlite3.connect(DB_PATH)
    
    # Obtenemos el "numero" del Registro mediante un JOIN
    query_escribanos = """
        SELECT e.*, r.numero as registro_numero 
        FROM Escribano e
        INNER JOIN Registro r ON e.registroId = r.numero
    """
    df_escribanos = pd.read_sql_query(query_escribanos, conn)

    # Obtenemos tabla de Aranceles
    df_aranceles = pd.read_sql_query("SELECT * FROM Arancel", conn)
    conn.close()

    
    # Minúsculas para Aranceles (evitar errores de espacios o mayúsculas)
    if 'codigoRenta' in df_aranceles.columns and 'descripcion' in df_aranceles.columns:
        df_aranceles['codigoRenta_clean'] = df_aranceles['codigoRenta'].astype(str).str.strip().str.lower()
        df_aranceles['descripcion_clean'] = df_aranceles['descripcion'].astype(str).str.strip().str.lower()
        
    return df_escribanos, df_aranceles

def calcular_honorario(monto: float, arancel: dict, cantidad_adicionales: int = 0) -> float:
    if not arancel: return 0.0
    honorario = 0.0
    
    # Parseo seguro de valores nulos desde la BD a 0.0
    maximo = float(arancel.get('maximo') or 0.0)
    minimo = float(arancel.get('minimo') or 0.0)
    porcentaje1 = float(arancel.get('porcentaje1') or 0.0)
    porcentaje2 = float(arancel.get('porcentaje2') or 0.0)
    porcentaje3 = float(arancel.get('porcentaje3') or 0.0)
    adicional = float(arancel.get('adicional') or 0.0)
    monto_fijo = float(arancel.get('monto') or 0.0)

    print (maximo, minimo, porcentaje1, porcentaje2, porcentaje3, adicional, monto_fijo)  # Debug: Imprime los parámetros del arancel

    # 1. Cálculo de base y excedente
    if maximo > 0 and monto > maximo:
        base_fija = (maximo * (porcentaje1 / 100.0)) if porcentaje1 > 0 else minimo
        excedente = monto - maximo
        calculo_excedente = (excedente * (porcentaje2 / 100.0)) if porcentaje2 > 0 else 0.0
        honorario = base_fija + calculo_excedente
    else:
        # Si no supera el máximo, calcula el porcentaje base (si existe)
        honorario = (monto * (porcentaje1 / 100.0)) if porcentaje1 > 0 else 0.0

    # 2. Control de tope mínimo (Piso obligatorio)
    if minimo > 0 and honorario < minimo:
        honorario = minimo

    # 3. Lógica de Adicionales
    if cantidad_adicionales > 0:
        extra_por_adicional = adicional * cantidad_adicionales
        honorario += monto_fijo + extra_por_adicional

    # 4. Lógica de Porcentaje Extra (Si aplica)
    if porcentaje3 > 0:
        honorario += (porcentaje3 / 100.0) * honorario

    return honorario

def validar_aranceles(row, df_ara):
    if df_ara.empty or not row.get('actos_resumen'):
        return False, 0.0, ""
    
    actos_str = str(row['actos_resumen'])
    if not actos_str.strip():
        return False, 0.0, ""

    total_calculado = 0.0
    actos_extraidos = actos_str.split(' ; ')
    
    for acto in actos_extraidos:
        partes = acto.split('|')
        if len(partes) == 3:
            codigo = partes[0].strip().lower()
            descripcion = partes[1].strip().lower()
            monto_acto = float(partes[2])
            print (codigo, descripcion, monto_acto)  # Debug: Imprime los datos del acto extraído
            # Buscar coincidencia en la BD
            arancel_bd = df_ara[
                (df_ara['codigoRenta_clean'] == codigo) &
                (df_ara['descripcion_clean'].apply(lambda x: x in descripcion or descripcion in x))
            ]
            
            if not arancel_bd.empty:
                # Convertimos la fila de Pandas a Diccionario para la función de cálculo
                arancel_dict = arancel_bd.iloc[0].to_dict()
                total_calculado += calcular_honorario(monto_acto, arancel_dict, cantidad_adicionales=0)

    arancel_pagado = float(row.get('arancel_tip', 0.0))
    diferencia = abs(arancel_pagado - total_calculado)
    
    if diferencia > 1000.0:
        msg = f"Inconsistencia en Arancel: El PDF declara ${arancel_pagado:,.2f}, pero el cálculo según la tabla es ${total_calculado:,.2f} (Diferencia de ${diferencia:,.2f})."
        return True, total_calculado, msg
    
    return False, total_calculado, ""

def validar_identidad(row, df_padron):
    # 1. Convertimos el registro extraído a String y quitamos espacios
    reg_dj = str(row['nro_registro']).strip() 
    
    cuit_dj = str(row['cuit_escribano']).strip()
    partes = cuit_dj.split('-')
    dni_extraido = partes[1].strip() if len(partes) == 3 else re.sub(r'\D', '', cuit_dj)[2:-1]
    dni_limpio = dni_extraido.lstrip("0")

    # 2. Convertimos la columna de la BD a String para que el cruce sea perfecto
    df_padron['registro_numero_str'] = df_padron['registro_numero'].astype(str).str.strip()
    
    # 3. Ahora filtramos comparando String contra String
    esc_reg = df_padron[df_padron['registro_numero_str'] == reg_dj] 
    
    if esc_reg.empty: 
        return True, f"El Registro N° {reg_dj} declarado en el documento no existe en la Base de Datos."
        
    match = esc_reg[esc_reg['dni'] == dni_limpio]
    if not match.empty:
        return False, match.iloc[0]['nombre']
    
    dnis_autorizados = ", ".join(esc_reg['dni'].tolist())
    msg = f"Identidad no autorizada: El DNI ({dni_limpio}) extraído del PDF no coincide con los Escribanos autorizados para el Registro {reg_dj} (DNI Esperados: {dnis_autorizados})."
    return True, msg

def procesar_y_validar_datos(lista_datos_extraidos):
    df_dj = pd.DataFrame(lista_datos_extraidos)
    df_esc, df_ara = obtener_datos_bd()

    resultados = []
    for _, row in df_dj.iterrows():
        dict_row = row.to_dict()
        
        err_id, msg_id = validar_identidad(dict_row, df_esc)
        err_ara, calc_ara, msg_ara = validar_aranceles(dict_row, df_ara)
        
        motivos = []
        if err_id: motivos.append(msg_id)
        if err_ara: motivos.append(msg_ara)
            
        dict_row['prioridad'] = "ALTA" if (err_id or err_ara) else "BAJA"
        dict_row['motivos_riesgo'] = " | ".join(motivos) if motivos else "Validación Exitosa"
        dict_row['nombre_oficial'] = msg_id if not err_id else "Desconocido"
        dict_row['arancel_calculado'] = calc_ara
        
        resultados.append(dict_row)
    print ("Resultados de Validación:", resultados)  # Debug: Imprime los resultados antes de retornar
    return resultados