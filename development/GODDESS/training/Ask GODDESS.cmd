@echo off
setlocal
title GODDESS
pushd "%~dp0"
if /I "%~1"=="--nf4" goto nf4
if not defined T1OS_GODDESS_MODEL_DIRECTORY set "T1OS_GODDESS_MODEL_DIRECTORY=%LOCALAPPDATA%\T1OS\GODDESS\models"
if defined T1OS_GODDESS_GGUF goto optimized
if exist "%T1OS_GODDESS_MODEL_DIRECTORY%\Gemma-4-E4B-Aggressive-Q5_K_M.gguf" goto optimized
if not exist "%T1OS_GODDESS_MODEL_DIRECTORY%\goddess-e4b-02-Q5_K_M.gguf" goto nf4

:optimized
where python.exe >nul 2>nul
if errorlevel 1 goto nf4
python.exe -B -u "%~dp0..\..\..\scripts\vm\goddess worker.py" --mode optimized
goto finish

:nf4
if not exist "runs\e4b-goddess-02\adapter\adapter_model.safetensors" goto missing
wsl.exe -d Ubuntu -- bash -lc "HF_HUB_OFFLINE=1 HF_HUB_DISABLE_PROGRESS_BARS=1 TRANSFORMERS_VERBOSITY=error ~/.local/share/goddess-training/venv/bin/python -B -u '../../../scripts/vm/goddess worker.py' --mode model"
:finish
set "RESULT=%errorlevel%"
if not "%RESULT%"=="0" pause
popd
exit /b %RESULT%

:missing
echo GODDESS^> I CAN'T FIND MY SAVED ADAPTER.
pause
popd
exit /b 1
