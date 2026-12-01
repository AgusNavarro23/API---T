"""
Interfaz de Prueba para el Módulo de PLN de Observaciones Notariales.

Ejecutar: python prueba_pln.py
Abrir en: http://localhost:8050

Permite cargar un PDF de Declaración Jurada y visualizar el análisis
completo del módulo de PLN sobre el campo de Observaciones.
"""

import os
import sys
import json
import fitz  # PyMuPDF
import re
import tempfile
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Form
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware

# Importar el procesador PLN
from pln_processor import procesar_observaciones

# Importar el extractor existente
from extractor import extraer_espacial, extraer_con_regex, extraer_texto_pdf_legacy

app = FastAPI(title="Prueba PLN - Observaciones Notariales", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Prueba PLN - Observaciones Notariales</title>
    <style>
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
            background: #0f172a;
            color: #e2e8f0;
            min-height: 100vh;
        }
        .container { max-width: 1200px; margin: 0 auto; padding: 24px; }
        h1 {
            font-size: 28px;
            font-weight: 700;
            margin-bottom: 8px;
            background: linear-gradient(135deg, #60a5fa, #a78bfa);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }
        .subtitle { color: #94a3b8; margin-bottom: 32px; font-size: 14px; }
        .upload-area {
            border: 2px dashed #334155;
            border-radius: 12px;
            padding: 48px;
            text-align: center;
            cursor: pointer;
            transition: all 0.3s;
            background: #1e293b;
        }
        .upload-area:hover { border-color: #60a5fa; background: #1e293b; }
        .upload-area.dragover { border-color: #60a5fa; background: #1e3a5f; }
        .upload-icon { font-size: 48px; margin-bottom: 16px; }
        .btn {
            background: linear-gradient(135deg, #3b82f6, #8b5cf6);
            color: white;
            border: none;
            padding: 12px 24px;
            border-radius: 8px;
            font-size: 14px;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.3s;
        }
        .btn:hover { transform: translateY(-1px); box-shadow: 0 4px 12px rgba(59,130,246,0.4); }
        .btn:disabled { opacity: 0.5; cursor: not-allowed; transform: none; }
        .results { margin-top: 32px; }
        .card {
            background: #1e293b;
            border-radius: 12px;
            padding: 24px;
            margin-bottom: 20px;
            border: 1px solid #334155;
        }
        .card-title {
            font-size: 18px;
            font-weight: 600;
            margin-bottom: 16px;
            display: flex;
            align-items: center;
            gap: 8px;
        }
        .badge {
            display: inline-block;
            padding: 4px 12px;
            border-radius: 20px;
            font-size: 12px;
            font-weight: 600;
        }
        .badge-green { background: #059669; color: white; }
        .badge-yellow { background: #d97706; color: white; }
        .badge-red { background: #dc2626; color: white; }
        .badge-blue { background: #2563eb; color: white; }
        .badge-purple { background: #7c3aed; color: white; }
        .field { margin-bottom: 12px; }
        .field-label { font-size: 12px; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.5px; }
        .field-value { font-size: 14px; margin-top: 4px; word-break: break-word; }
        .field-value.highlight { color: #60a5fa; font-weight: 600; }
        .json-view {
            background: #0f172a;
            border-radius: 8px;
            padding: 16px;
            font-family: 'Fira Code', monospace;
            font-size: 13px;
            overflow-x: auto;
            white-space: pre-wrap;
            word-break: break-word;
            max-height: 400px;
            overflow-y: auto;
        }
        .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
        @media (max-width: 768px) { .grid-2 { grid-template-columns: 1fr; } }
        .loading { text-align: center; padding: 48px; }
        .spinner {
            width: 40px; height: 40px;
            border: 3px solid #334155;
            border-top-color: #60a5fa;
            border-radius: 50%;
            animation: spin 1s linear infinite;
            margin: 0 auto 16px;
        }
        @keyframes spin { to { transform: rotate(360deg); } }
        .tabs { display: flex; gap: 8px; margin-bottom: 20px; }
        .tab {
            padding: 8px 16px;
            border-radius: 8px;
            cursor: pointer;
            font-size: 13px;
            font-weight: 500;
            background: #334155;
            color: #94a3b8;
            border: none;
            transition: all 0.2s;
        }
        .tab.active { background: #3b82f6; color: white; }
        .tab:hover:not(.active) { background: #475569; }
        .tab-content { display: none; }
        .tab-content.active { display: block; }
        .text-obs {
            background: #0f172a;
            border-radius: 8px;
            padding: 16px;
            font-size: 14px;
            line-height: 1.6;
            border-left: 4px solid #3b82f6;
            margin-bottom: 16px;
        }
    </style>
</head>
<body>
    <div class="container">
        <h1>Prueba PLN - Observaciones Notariales</h1>
        <p class="subtitle">Cargue un PDF de Declaración Jurada para analizar el campo de Observaciones</p>

        <div class="upload-area" id="uploadArea" onclick="document.getElementById('fileInput').click()">
            <div class="upload-icon">&#128196;</div>
            <p style="font-size: 16px; margin-bottom: 8px;">Arrastre un PDF aquí o haga clic para seleccionar</p>
            <p style="color: #64748b; font-size: 13px;">Solo archivos PDF de Declaraciones Juradas</p>
            <input type="file" id="fileInput" accept=".pdf" style="display:none" onchange="handleFile(this.files[0])">
        </div>

        <div style="margin-top: 16px; display: flex; gap: 12px; align-items: center; justify-content: center;">
            <label for="fechaDJ" style="font-size: 13px; color: #94a3b8;">Fecha de la DJ (para cotización BCRA):</label>
            <input type="date" id="fechaDJ" style="padding: 8px 12px; border-radius: 8px; border: 1px solid #334155; background: #1e293b; color: #e2e8f0; font-size: 13px;">
        </div>

        <div id="loading" class="loading" style="display:none">
            <div class="spinner"></div>
            <p>Procesando PDF y analizando observaciones...</p>
        </div>

        <div id="results" class="results" style="display:none"></div>
    </div>

    <script>
        const uploadArea = document.getElementById('uploadArea');
        uploadArea.addEventListener('dragover', e => { e.preventDefault(); uploadArea.classList.add('dragover'); });
        uploadArea.addEventListener('dragleave', () => uploadArea.classList.remove('dragover'));
        uploadArea.addEventListener('drop', e => {
            e.preventDefault();
            uploadArea.classList.remove('dragover');
            if (e.dataTransfer.files.length) handleFile(e.dataTransfer.files[0]);
        });

        async function handleFile(file) {
            if (!file || !file.name.toLowerCase().endsWith('.pdf')) {
                alert('Solo se aceptan archivos PDF');
                return;
            }
            document.getElementById('loading').style.display = 'block';
            document.getElementById('results').style.display = 'none';

            // Obtener fecha de la DJ si se ingresó
            const fechaInput = document.getElementById('fechaDJ');
            let fechaDJ = '';
            if (fechaInput && fechaInput.value) {
                // Convertir de YYYY-MM-DD a DD/MM/AAAA
                const parts = fechaInput.value.split('-');
                fechaDJ = `${parts[2]}/${parts[1]}/${parts[0]}`;
            }

            const formData = new FormData();
            formData.append('archivo', file);
            if (fechaDJ) formData.append('fecha_dj', fechaDJ);

            try {
                const res = await fetch('/api/analizar', { method: 'POST', body: formData });
                const data = await res.json();
                renderResults(data);
            } catch (err) {
                document.getElementById('results').innerHTML =
                    `<div class="card"><div class="card-title" style="color:#ef4444">Error</div><p>${err.message}</p></div>`;
                document.getElementById('results').style.display = 'block';
            } finally {
                document.getElementById('loading').style.display = 'none';
            }
        }

        function renderResults(data) {
            const container = document.getElementById('results');
            if (data.error) {
                container.innerHTML = `<div class="card"><div class="card-title" style="color:#ef4444">&#9888; Error</div><p>${data.error}</p></div>`;
                container.style.display = 'block';
                return;
            }

            const pln = data.pln || {};
            const intencion = pln.intencion_juridica || {};
            const montos = pln.montos_moneda_extranjera || [];
            const multiplicadores = pln.multiplicadores || {};

            let html = '';

            // Card: Observaciones extraídas
            html += `
            <div class="card">
                <div class="card-title">&#128221; Observaciones Extraídas del PDF</div>
                <div class="text-obs">${data.observaciones || '<em>No se encontraron observaciones</em>'}</div>
                <div class="field">
                    <div class="field-label">Archivo</div>
                    <div class="field-value">${data.archivo || 'N/A'}</div>
                </div>
            </div>`;

            // Tabs para los 3 ejes
            html += `
            <div class="tabs">
                <button class="tab active" onclick="showTab('eje1', this)">Eje 1: Intención Jurídica</button>
                <button class="tab" onclick="showTab('eje2', this)">Eje 2: Moneda Extranjera</button>
                <button class="tab" onclick="showTab('eje3', this)">Eje 3: Multiplicadores</button>
                <button class="tab" onclick="showTab('json', this)">JSON Completo</button>
            </div>`;

            // Tab Eje 1
            html += `<div id="tab-eje1" class="tab-content active">`;
            if (intencion.intencion_detectada) {
                html += `
                <div class="card">
                    <div class="card-title">
                        &#9878; Intención Jurídica Detectada
                        <span class="badge badge-purple">${intencion.intencion_detectada}</span>
                        <span class="badge badge-blue">${(intencion.confianza * 100).toFixed(0)}% confianza</span>
                    </div>
                    <div class="grid-2">
                        <div class="field">
                            <div class="field-label">Acto Notarial</div>
                            <div class="field-value highlight">${intencion.acto_notarial || 'N/A'}</div>
                        </div>
                        <div class="field">
                            <div class="field-label">¿Es Exención Fiscal?</div>
                            <div class="field-value">${intencion.es_exencion_fiscal ? '<span class="badge badge-yellow">SÍ</span>' : '<span class="badge badge-green">NO</span>'}</div>
                        </div>
                    </div>
                    ${intencion.detalles && intencion.detalles.length > 0 ? `
                    <div class="field" style="margin-top:12px">
                        <div class="field-label">Detalles del Análisis</div>
                        <div class="field-value">${intencion.detalles.map(d => '&#8226; ' + d).join('<br>')}</div>
                    </div>` : ''}
                </div>`;
            } else {
                html += `<div class="card"><div class="card-title">&#9878; Intención Jurídica</div><p style="color:#94a3b8">No se detectó intención jurídica específica en las observaciones.</p></div>`;
            }
            html += `</div>`;

            // Tab Eje 2
            html += `<div id="tab-eje2" class="tab-content">`;
            if (montos.length > 0) {
                for (const m of montos) {
                    html += `
                    <div class="card">
                        <div class="card-title">&#128176; Moneda Extranjera Detectada
                            <span class="badge badge-green">${m.moneda}</span>
                        </div>
                        <div class="grid-2">
                            <div class="field">
                                <div class="field-label">Monto Original</div>
                                <div class="field-value highlight">${m.moneda} ${m.monto_original}</div>
                            </div>
                            <div class="field">
                                <div class="field-label">Monto Numérico</div>
                                <div class="field-value">${m.monto_numerico.toLocaleString('es-AR')}</div>
                            </div>
                            <div class="field">
                                <div class="field-label">Cotización BNA (ARS)</div>
                                <div class="field-value">$${m.cotizacion_bna.toLocaleString('es-AR')}</div>
                            </div>
                            <div class="field">
                                <div class="field-label">Total en Pesos</div>
                                <div class="field-value highlight">$${m.monto_en_pesos.toLocaleString('es-AR', {minimumFractionDigits:2})}</div>
                            </div>
                        </div>`;

                    // Mostrar comparación de cotizaciones si hay datos del escribano
                    if (m.cotizacion_escribano !== null && m.cotizacion_escribano !== undefined) {
                        const dif = m.diferencia_porcentual || 0;
                        const signo = dif > 0 ? '+' : '';
                        const colorBadge = dif > 0 ? 'badge-yellow' : 'badge-green';
                        html += `
                        <div class="grid-2" style="margin-top:12px; padding-top:12px; border-top:1px solid #334155;">
                            <div class="field">
                                <div class="field-label">Cotización Escribano</div>
                                <div class="field-value">$${m.cotizacion_escribano.toLocaleString('es-AR')}</div>
                            </div>
                            <div class="field">
                                <div class="field-label">Diferencia</div>
                                <div class="field-value">
                                    <span class="badge ${colorBadge}">${signo}${dif}%</span>
                                    <span style="color:#94a3b8; font-size:12px; margin-left:8px;">($${m.diferencia.toLocaleString('es-AR')})</span>
                                </div>
                            </div>
                        </div>`;
                    }

                    html += `
                        <div class="field" style="margin-top:12px">
                            <div class="field-label">Texto detectado</div>
                            <div class="field-value" style="font-style:italic">"${m.texto_match}"</div>
                        </div>
                    </div>`;
                }
                if (pln.total_en_pesos_moneda_extranjera > 0) {
                    html += `<div class="card" style="border-color:#059669"><div class="card-title" style="color:#059669">&#128176; Total Moneda Extranjera en Pesos: $${pln.total_en_pesos_moneda_extranjera.toLocaleString('es-AR', {minimumFractionDigits:2})}</div></div>`;
                }
            } else {
                html += `<div class="card"><div class="card-title">&#128176; Moneda Extranjera</div><p style="color:#94a3b8">No se detectaron montos en moneda extranjera.</p></div>`;
            }
            html += `</div>`;

            // Tab Eje 3
            html += `<div id="tab-eje3" class="tab-content">`;
            if (multiplicadores && multiplicadores.cantidad_extraida > 0) {
                html += `
                <div class="card">
                    <div class="card-title">&#128200; Multiplicador Paramétrico
                        <span class="badge badge-purple">${multiplicadores.entidad}</span>
                    </div>
                    <div class="grid-2">
                        <div class="field">
                            <div class="field-label">Cantidad Extraída</div>
                            <div class="field-value highlight">${multiplicadores.cantidad_extraida}</div>
                        </div>
                        <div class="field">
                            <div class="field-label">Fuente</div>
                            <div class="field-value">"${multiplicadores.fuente}"</div>
                        </div>
                    </div>
                    ${multiplicadores.ventana_texto ? `
                    <div class="field" style="margin-top:12px">
                        <div class="field-label">Contexto (ventana de ±80 chars)</div>
                        <div class="field-value" style="font-style:italic; background:#0f172a; padding:8px; border-radius:4px;">"${multiplicadores.ventana_texto}"</div>
                    </div>` : ''}
                </div>`;
            } else {
                html += `<div class="card"><div class="card-title">&#128200; Multiplicadores</div><p style="color:#94a3b8">No se detectaron multiplicadores paramétricos.</p></div>`;
            }
            html += `</div>`;

            // Tab JSON
            html += `<div id="tab-json" class="tab-content">`;
            html += `<div class="card"><div class="card-title">&#128196; JSON Completo del Análisis PLN</div>`;
            html += `<div class="json-view">${JSON.stringify(pln, null, 2)}</div>`;
            html += `</div>`;
            html += `</div>`;

            // Resumen
            if (pln.resumen) {
                html += `<div class="card" style="border-color:#60a5fa"><div class="card-title" style="color:#60a5fa">&#128269; Resumen del Análisis</div><div class="field-value">${pln.resumen}</div></div>`;
            }

            container.innerHTML = html;
            container.style.display = 'block';
        }

        function showTab(tabId, btn) {
            document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
            document.querySelectorAll('.tab').forEach(el => el.classList.remove('active'));
            document.getElementById('tab-' + tabId).classList.add('active');
            btn.classList.add('active');
        }
    </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
async def home():
    """Página principal con interfaz de carga de PDF."""
    return HTML_TEMPLATE


@app.post("/api/analizar")
async def analizar_pdf(archivo: UploadFile = File(...), fecha_dj: str = Form(default=None)):
    """
    Recibe un PDF, extrae las observaciones y ejecuta el análisis PLN.
    """
    if not archivo.filename or not archivo.filename.lower().endswith(".pdf"):
        return JSONResponse(
            status_code=400,
            content={"error": "Solo se aceptan archivos PDF"},
        )

    # Guardar temporalmente
    tmp_dir = tempfile.mkdtemp()
    tmp_path = os.path.join(tmp_dir, archivo.filename)

    try:
        with open(tmp_path, "wb") as f:
            content = await archivo.read()
            f.write(content)

        # Intentar extracción espacial primero, luego regex
        datos = extraer_espacial(tmp_path, archivo.filename)
        if datos is None:
            texto_legacy = extraer_texto_pdf_legacy(tmp_path)
            datos = extraer_con_regex(texto_legacy, archivo.filename)

        if datos is None:
            return JSONResponse(
                status_code=422,
                content={"error": "No se pudo extraer datos del PDF"},
            )

        observaciones = datos.get("observaciones", "")
        # Usar fecha del formulario si se provee, si no la del PDF
        fecha_acto = fecha_dj or datos.get("fecha_acto", "")

        # Ejecutar análisis PLN con la fecha de la DJ para cotización
        resultado_pln = procesar_observaciones(observaciones, fecha_acto)

        return {
            "archivo": archivo.filename,
            "observaciones": observaciones,
            "datos_extraidos": {
                "nro_registro": datos.get("nro_registro"),
                "cuit_escribano": datos.get("cuit_escribano"),
                "fecha_acto": fecha_acto,
                "arancel_tip": datos.get("arancel_tip"),
                "actos_resumen": datos.get("actos_resumen"),
            },
            "pln": resultado_pln,
        }

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"error": f"Error procesando PDF: {str(e)}"},
        )
    finally:
        # Limpiar archivos temporales
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        if os.path.exists(tmp_dir):
            os.rmdir(tmp_dir)


@app.post("/api/analizar-texto")
async def analizar_texto(texto: str = Form(...), fecha_dj: str = Form(default=None)):
    """
    Endpoint para analizar directamente un texto de observaciones sin PDF.
    Útil para testing rápido.
    """
    resultado_pln = procesar_observaciones(texto, fecha_dj)
    return {
        "texto": texto,
        "fecha_dj": fecha_dj,
        "pln": resultado_pln,
    }


@app.get("/api/health")
async def health_check():
    return {"status": "ok", "servicio": "Prueba PLN Observaciones"}


if __name__ == "__main__":
    import uvicorn
    print("=" * 60)
    print("  Prueba PLN - Observaciones Notariales")
    print("  Abrir en: http://localhost:8050")
    print("=" * 60)
    uvicorn.run("prueba_pln:app", host="0.0.0.0", port=8050, reload=True)
