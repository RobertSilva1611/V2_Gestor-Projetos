@echo off
title FluxoBI - Gestao de Projetos e Tarefas
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERRO] Ambiente virtual .venv nao encontrado.
    echo Crie com: python -m venv .venv
    pause
    exit /b 1
)

call .venv\Scripts\activate.bat
echo Inicializando banco de dados...
python -c "from database.migrations import init_database; init_database()"
echo Iniciando servidor Streamlit...
streamlit run app.py --server.port 8080 --server.address 0.0.0.0
pause