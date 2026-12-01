from fastapi import FastAPI, UploadFile, File, BackgroundTasks, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator
from typing import List, Optional
import shutil
import os
import uuid
from datetime import datetime

from extractor import analizar_dj
from validador import procesar_y_validar_datos
from jwt_utils import verify_token

app = FastAPI(title="Motor de Validacion Notarial", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

TEMP_DIR = "temp_uploads"
os.makedirs(TEMP_DIR, exist_ok=True)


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

class ProcesarBatchResponse(BaseModel):
    status: str
    total_procesados: int
    data: List[dict]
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


def procesar_en_background(task_id: str, rutas_archivos: List[tuple]):
    datos_extraidos = []

    for ruta_temp, nombre_archivo in rutas_archivos:
        try:
            datos = analizar_dj(ruta_temp, nombre_archivo)
            if datos:
                datos_extraidos.append(datos)
        except Exception as e:
            print(f"Error procesando {nombre_archivo}: {e}")
        finally:
            if os.path.exists(ruta_temp):
                os.remove(ruta_temp)

    if not datos_extraidos:
        resultados_cache[task_id] = {
            "status": "error",
            "mensaje": "No se pudo extraer texto de los PDFs.",
            "total_procesados": 0,
            "data": [],
        }
        return

    resultados_validados = procesar_y_validar_datos(datos_extraidos)

    resultados_cache[task_id] = {
        "status": "success",
        "total_procesados": len(resultados_validados),
        "data": resultados_validados,
    }


# ==========================================
# ENDPOINTS
# ==========================================

@app.post("/api/procesar-batch", response_model=ProcesarBatchResponse)
async def procesar_batch(
    archivos: List[UploadFile] = File(...),
    background_tasks: BackgroundTasks = BackgroundTasks(),
):
    if not archivos:
        raise HTTPException(status_code=400, detail="No se enviaron archivos")

    for archivo in archivos:
        if not archivo.filename or not archivo.filename.lower().endswith(".pdf"):
            raise HTTPException(
                status_code=400,
                detail=f"Archivo invalido: '{archivo.filename}'. Solo se aceptan archivos PDF.",
            )

    task_id = str(uuid.uuid4())
    rutas_archivos = []

    for archivo in archivos:
        ruta_temp = os.path.join(TEMP_DIR, f"{task_id}_{archivo.filename}")
        with open(ruta_temp, "wb") as buffer:
            shutil.copyfileobj(archivo.file, buffer)
        rutas_archivos.append((ruta_temp, archivo.filename))

    background_tasks.add_task(procesar_en_background, task_id, rutas_archivos)

    procesar_en_background(task_id, rutas_archivos)

    resultado = resultados_cache.get(task_id, {})
    return resultado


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
