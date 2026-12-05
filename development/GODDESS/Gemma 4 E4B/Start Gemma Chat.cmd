@echo off
setlocal
set "HOME_DIR=%~dp0"
set "SERVER=%HOME_DIR%runtime\llama-server.exe"
if not defined T1OS_GODDESS_MODEL_DIRECTORY set "T1OS_GODDESS_MODEL_DIRECTORY=%LOCALAPPDATA%\T1OS\GODDESS\models"
set "MODEL=%T1OS_GODDESS_MODEL_DIRECTORY%\goddess-e4b-02-Q5_K_M.gguf"
set "DRAFT=%T1OS_GODDESS_MODEL_DIRECTORY%\mtp-gemma-4-E4B-it-Q8_0.gguf"

if not exist "%SERVER%" goto missing
if not exist "%MODEL%" goto missing
if not exist "%DRAFT%" goto missing

echo GODDESS chat: http://127.0.0.1:9931/
echo Press Ctrl+C to stop the server.
"%SERVER%" --model "%MODEL%" --no-mmproj --alias goddess-q5 ^
  --spec-type draft-mtp --spec-draft-model "%DRAFT%" --spec-draft-n-max 1 ^
  --host 127.0.0.1 --port 9931 --cors-origins http://127.0.0.1:9931 ^
  --device CUDA0 --gpu-layers auto --fit-target 1536 --ctx-size 4096 --parallel 1 ^
  --cache-ram 0 --sleep-idle-seconds 90 --jinja --offline --no-agent
exit /b %errorlevel%

:missing
echo GODDESS needs llama-server and the Q5 and draft models in "%T1OS_GODDESS_MODEL_DIRECTORY%".
exit /b 1
