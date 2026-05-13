@echo off
setlocal

cd /d "%~dp0"

set "DFDS_PROJECT_DIR=%~dp0"
set "YOLO_PROJECT_DIR=%~dp0"
set "DETECTOR_PROJECT_DIR=%~dp0"
set "FATIGUE_MODEL_PATH=%~dp0models\fatigues.pt"
set "DROWSY_ALARM_PATH=%~dp0alarm1.mp3"
set "YAWN_ALARM_PATH=%~dp0alarm2.mp3"
set "DISABLE_SUPABASE_AUTH=1"
set "LOCAL_DRIVER_EMAIL=local_driver@example.com"

if not exist "%DFDS_PROJECT_DIR%" (
    echo Project folder not found:
    echo %DFDS_PROJECT_DIR%
    pause
    exit /b 1
)

if not exist "%FATIGUE_MODEL_PATH%" (
    echo Missing fatigue model:
    echo %FATIGUE_MODEL_PATH%
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating local Python environment...
    python -m venv .venv
    if errorlevel 1 (
        echo Could not create .venv. Make sure Python is installed and available as python.
        pause
        exit /b 1
    )
)

call ".venv\Scripts\activate.bat"

if not exist ".venv\Scripts\streamlit.exe" (
    echo Installing Streamlit app dependencies...
    python -m pip install --upgrade pip
    python -m pip install -r requirements_streamlit_driver.txt
    if errorlevel 1 (
        echo Dependency installation failed.
        pause
        exit /b 1
    )
)

echo Starting Driver Drowsiness Streamlit app...
echo Local URL: http://localhost:8501
python -m streamlit run streamlit_driver_app.py --server.port 8501

pause
