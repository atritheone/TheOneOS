@echo off
setlocal
call "%~1\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 exit /b 1
cl.exe /nologo /MT /std:c++17 /EHsc /O2 /utf-8 /W4 /WX /DLINTEL_DISTRO=L\"%~3\" /Fo"%~2\launcher.obj" /Fe"%~2\lintel.exe" "%~dp0launcher.cpp" /link /SUBSYSTEM:CONSOLE /DYNAMICBASE /NXCOMPAT
exit /b %errorlevel%
