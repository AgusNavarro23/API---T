from fastapi import FastAPI, UploadFile, File, BackgroundTasks, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator
from typing import List, Optional
import asyncio
import os
import uuid
from datetime import datetime

from extractor import analizar_dj, verificar_pdf_nativo
from validador import procesar_y_validar_datos
from jwt_utils import verify_token

app = FastAPI(title="Motor de Validacion Notarial", version="2.0.0")

ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")
    if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

TEMP_DIR = "temp_uploads"
os.makedirs(TEMP_DIR, exist_ok=True)

MAX_PAYLOAD_BYTES = 50 * 1024 * 1024  # 50 MB por lote (R-04)
MAX_CONCURRENT_JOBS = int(os.getenv("MAX_CONCURRENT_JOBS", "5"))
_active_jobs = 0
_jobs_lock = asyncio.Lock()


# ==========================================
# MIDDLEWARE DE AUTENTICACION JWT
# ==========================================

WHITELIST_PATHS = {"/api/health"}


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    if request.method == "OPTIONS" or request.url.path in WHITELIST_PATHS:
        return await call_next(request)

    auth_header = request.headers.get("authorization", "")
    token = auth_header.replace("Bearer ", "")

    if not token:
        return JSONResponse(
            {"error": "Token de autenticacion requerido"},
            status_code=401,
        )

    payload = verify_token(token)
    if not payload:
        return JSONResponse(
            {"error": "Token invalido o expirado"},
            status_code=401,
        )

    request.state.user = payload
    return await call_next(request)


# ==========================================
# MODELOS PYDANTIC
# ==========================================

class ProcesarBatchAcceptedResponse(BaseModel):
    status: str
    task_id: str
    total_archivos: int
    total_procesados: int = 0
    data: List[dict] = []
    archivos_omitidos: List[dict] = []
    mensaje: Optional[str] = None


class ActoDetalle(BaseModel):
    codigo: str
    descripcion: str
    monto: float

    @field_validator("monto")
    @classmethod
    def monto_positivo(cls, v):
        if v < 0:
            raise ValueError("El monto no puede ser negativo")
        return v


class ValidacionRequest(BaseModel):
    archivo_origen: str
    nro_registro: int
    cuit_escribano: str
    fecha_acto: str

    @field_validator("nro_registro")
    @classmethod
    def registro_positivo(cls, v):
        if v <= 0:
            raise ValueError("El numero de registro debe ser positivo")
        return v

    @field_validator("fecha_acto")
    @classmethod
    def fecha_valida(cls, v):
        try:
            datetime.strptime(v, "%d/%m/%Y")
        except ValueError:
            raise ValueError("Formato de fecha invalido. Use DD/MM/AAAA")
        return v


# ==========================================
# PROCESAMIENTO
# ==========================================

resultados_cache = {}


def _normalizar_datos_pydantic(datos: dict) -> dict:
    """Valida campos mínimos extraídos mediante Pydantic antes de pasar al motor de reglas."""
    nro_reg = int(datos.get("nro_registro") or 0)
    fecha_acto = str(datos.get("fecha_acto") or "")
    if nro_reg > 0 and fecha_acto and fecha_acto != "No encontrado":
        ValidacionRequest(
            archivo_origen=str(datos.get("archivo_origen") or ""),
            nro_registro=nro_reg,
            cuit_escribano=str(datos.get("cuit_escribano") or "No encontrado"),
            fecha_acto=fecha_acto,
        )
    return datos


async def procesar_en_background(task_id: str, rutas_archivos: List[tuple]):
    global _active_jobs
    datos_extraidos = []
    archivos_omitidos = []

    try:
        for ruta_temp, nombre_archivo in rutas_archivos:
            try:
                es_valido, motivo_invalido = await asyncio.to_thread(verificar_pdf_nativo, ruta_temp)
                if not es_valido:
                    archivos_omitidos.append({"archivo": nombre_archivo, "motivo": motivo_invalido})
                    continue

                datos = await asyncio.to_thread(analizar_dj, ruta_temp, nombre_archivo)
                if datos:
                    try:
                        _normalizar_datos_pydantic(datos)
                    except Exception as val_err:
                        # Mantener el registro para que el motor determinístico lo marque en ROJO con trazabilidad
                        datos["_pydantic_warning"] = str(val_err)
                    datos_extraidos.append(datos)
                else:
                    archivos_omitidos.append({"archivo": nombre_archivo, "motivo": "No se pudo extraer estructura del PDF."})
            except Exception as e:
                print(f"Error procesando {nombre_archivo}: {e}")
                archivos_omitidos.append({"archivo": nombre_archivo, "motivo": f"Error de parseo: {e}"})
            finally:
                if os.path.exists(ruta_temp):
                    os.remove(ruta_temp)

        if not datos_extraidos:
            resultados_cache[task_id] = {
                "status": "error",
                "task_id": task_id,
                "mensaje": "No se pudo extraer texto valido de ninguno de los PDFs.",
                "total_procesados": 0,
                "data": [],
                "archivos_omitidos": archivos_omitidos,
            }
            return

        resultados_validados = await asyncio.to_thread(procesar_y_validar_datos, datos_extraidos)

        resultados_cache[task_id] = {
            "status": "success",
            "task_id": task_id,
            "total_procesados": len(resultados_validados),
            "data": resultados_validados,
            "archivos_omitidos": archivos_omitidos,
        }
    finally:
        async with _jobs_lock:
            _active_jobs = max(0, _active_jobs - 1)


# ==========================================
# ENDPOINTS
# ==========================================

@app.post("/api/procesar-batch", status_code=202, response_model=ProcesarBatchAcceptedResponse)
async def procesar_batch(
    archivos: List[UploadFile] = File(...),
    background_tasks: BackgroundTasks = BackgroundTasks(),
):
    global _active_jobs
    if not archivos:
        raise HTTPException(status_code=400, detail="No se enviaron archivos")

    async with _jobs_lock:
        if _active_jobs >= MAX_CONCURRENT_JOBS:
            raise HTTPException(
                status_code=429,
                detail="Servidor ocupado procesando lotes concurrentes. Intente nuevamente en unos segundos.",
            )
        _active_jobs += 1

    task_id = str(uuid.uuid4())
    rutas_archivos = []
    total_bytes = 0

    try:
        for archivo in archivos:
            if not archivo.filename or not archivo.filename.lower().endswith(".pdf"):
                raise HTTPException(
                    status_code=400,
                    detail=f"Archivo invalido: '{archivo.filename}'. Solo se aceptan archivos PDF.",
                )

            contenido = await archivo.read()
            total_bytes += len(contenido)
            if total_bytes > MAX_PAYLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="El lote supera el limite maximo permitido de 50 MB.",
                )

            ruta_temp = os.path.join(TEMP_DIR, f"{task_id}_{os.path.basename(archivo.filename)}")
            with open(ruta_temp, "wb") as buffer:
                buffer.write(contenido)
            rutas_archivos.append((ruta_temp, archivo.filename))
    except Exception:
        for ruta_temp, _ in rutas_archivos:
            if os.path.exists(ruta_temp):
                os.remove(ruta_temp)
        async with _jobs_lock:
            _active_jobs = max(0, _active_jobs - 1)
        raise

    resultados_cache[task_id] = {
        "status": "processing",
        "task_id": task_id,
        "total_archivos": len(rutas_archivos),
        "total_procesados": 0,
        "data": [],
        "archivos_omitidos": [],
        "mensaje": "Lote aceptado para procesamiento asincrono.",
    }

    background_tasks.add_task(procesar_en_background, task_id, rutas_archivos)
    return resultados_cache[task_id]


@app.get("/api/estado/{task_id}")
async def consultar_estado(task_id: str):
    resultado = resultados_cache.get(task_id)
    if not resultado:
        raise HTTPException(status_code=404, detail="Tarea no encontrada")
    return resultado


@app.get("/api/health")
async def health_check():
    return {
        "status": "ok",
        "servicio": "Motor de Validacion Notarial",
        "version": "2.0.0",
        "timestamp": datetime.now().isoformat(),
    }


# ==========================================
# ENDPOINT DE PRUEBA - PLN OBSERVACIONES
# ==========================================

class PLNTestRequest(BaseModel):
    texto: str
    fecha_dj: Optional[str] = None


@app.post("/api/test-pln")
async def test_pln(request: PLNTestRequest):
    """
    Endpoint de prueba para el módulo de PLN de observaciones.
    Recibe un texto de observaciones y devuelve el análisis completo.
    """
    from pln_processor import procesar_observaciones

    resultado = procesar_observaciones(request.texto, request.fecha_dj)
    return {
        "status": "success",
        "input": request.texto,
        "resultado_pln": resultado,
    }
