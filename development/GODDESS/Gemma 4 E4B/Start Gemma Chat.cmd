@echo off
setlocal
set "HOME_DIR=%~dp0"
set "SERVER=%HOME_DIR%runtime\llama-server.exe"
if not defined T1OS_GODDESS_MODEL_DIRECTORY set "T1OS_GODDESS_MODEL_DIRECTORY=%LOCALAPPDATA%\T1OS\GODDESS\models"
set "MODEL=%T1OS_GODDESS_MODEL_DIRECTORY%\Gemma-4-E4B-Aggressive-Q5_K_M.gguf"
set "ADAPTER=%T1OS_GODDESS_MODEL_DIRECTORY%\goddess-e4b-02-lora-f32.gguf"

if not exist "%SERVER%" goto missing
if not exist "%MODEL%" goto missing
if not exist "%ADAPTER%" goto missing

echo GODDESS chat: http://127.0.0.1:9931/
echo Press Ctrl+C to stop the server.
"%SERVER%" --model "%MODEL%" --lora "%ADAPTER%" --no-mmproj --alias goddess-e4b-aggressive ^
  --host 127.0.0.1 --port 9931 --cors-origins http://127.0.0.1:9931 ^
  --device CUDA0 --gpu-layers auto --fit-target 1536 --ctx-size 4096 --parallel 1 ^
  --cache-ram 0 --sleep-idle-seconds 90 --jinja --offline --no-agent
exit /b %errorlevel%

:missing
echo GODDESS needs llama-server and the Aggressive Q5 model and LoRA adapter in "%T1OS_GODDESS_MODEL_DIRECTORY%".
exit /b 1
