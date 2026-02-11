@echo off
setlocal

set "GOEXE=V:\tools\develop\go\go1.25.6.windows-amd64\go\bin\go.exe"
set "MINGW_GCC=D:\cygwin64\bin\x86_64-w64-mingw32-gcc.exe"
set "MINGW_GXX=D:\cygwin64\bin\x86_64-w64-mingw32-g++.exe"

if not exist "%GOEXE%" (
  echo [ERROR] go.exe not found: %GOEXE%
  exit /b 2
)

if not exist "%MINGW_GCC%" (
  echo [ERROR] MinGW GCC not found: %MINGW_GCC%
  exit /b 2
)

if not exist "%MINGW_GXX%" (
  echo [ERROR] MinGW G++ not found: %MINGW_GXX%
  exit /b 2
)

echo Setting Go CC/CXX to MinGW...
"%GOEXE%" env -w CC=%MINGW_GCC%
if errorlevel 1 (
  echo [ERROR] Failed to set CC
  exit /b 1
)

"%GOEXE%" env -w CXX=%MINGW_GXX%
if errorlevel 1 (
  echo [ERROR] Failed to set CXX
  exit /b 1
)

echo Done. Current values:
"%GOEXE%" env CC
"%GOEXE%" env CXX

exit /b 0

