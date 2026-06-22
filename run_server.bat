@echo off
echo Activando entorno virtual...
call venv\Scripts\activate

echo Iniciando servidor FastAPI...
uvicorn main:app --reload

pause