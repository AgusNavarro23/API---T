from fastapi import FastAPI, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from typing import List
import shutil
import os

from extractor import analizar_dj
from validador import procesar_y_validar_datos

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

TEMP_DIR = "temp_uploads"
os.makedirs(TEMP_DIR, exist_ok=True)

@app.post("/api/procesar-batch")
async def procesar_batch(archivos: List[UploadFile] = File(...)):
    datos_extraidos = []
    
    for archivo in archivos:
        ruta_temp = os.path.join(TEMP_DIR, archivo.filename)
        with open(ruta_temp, "wb") as buffer:
            shutil.copyfileobj(archivo.file, buffer)
            
        datos = analizar_dj(ruta_temp, archivo.filename)
        if datos:
            datos_extraidos.append(datos)
            
        os.remove(ruta_temp) 

    if not datos_extraidos:
        return {"status": "error", "mensaje": "No se pudo extraer texto de los PDFs."}

    resultados_validados = procesar_y_validar_datos(datos_extraidos)

    return {
        "status": "success",
        "total_procesados": len(resultados_validados),
        "data": resultados_validados
    }