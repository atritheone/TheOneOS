@echo off
setlocal
set "HOME_DIR=%~dp0"
set "SERVER=%HOME_DIR%runtime\llama-server.exe"
set "MODEL=%HOME_DIR%models\gemma-4-E4B_q4_0-it.gguf"
set "PROJECTOR=%HOME_DIR%models\gemma-4-E4B-it-mmproj.gguf"

if not exist "%SERVER%" goto missing
if not exist "%MODEL%" goto missing
if not exist "%PROJECTOR%" goto missing

echo Gemma 4 E4B chat: http://127.0.0.1:9931/
echo Press Ctrl+C to stop the server.
"%SERVER%" --model "%MODEL%" --mmproj "%PROJECTOR%" --alias gemma-4-e4b ^
  --host 127.0.0.1 --port 9931 --cors-origins http://127.0.0.1:9931 ^
  --device CUDA0 --gpu-layers auto --fit-target 1536 --ctx-size 4096 --parallel 1 ^
  --cache-ram 0 --sleep-idle-seconds 90 --jinja --offline --no-agent
exit /b %errorlevel%

:missing
echo Gemma 4 E4B runtime or model files are missing. Check the runtime and models folders.
exit /b 1
