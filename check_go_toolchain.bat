@echo off
setlocal enabledelayedexpansion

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

for /f "usebackq delims=" %%i in (`"%GOEXE%" env CC`) do set "CUR_CC=%%i"
for /f "usebackq delims=" %%i in (`"%GOEXE%" env CXX`) do set "CUR_CXX=%%i"

echo Current CC : !CUR_CC!
echo Current CXX: !CUR_CXX!

if /i not "!CUR_CC!"=="%MINGW_GCC%" (
  echo [FAIL] CC is not MinGW compiler.
  exit /b 1
)

if /i not "!CUR_CXX!"=="%MINGW_GXX%" (
  echo [FAIL] CXX is not MinGW compiler.
  exit /b 1
)

echo [OK] Go toolchain is configured correctly.
exit /b 0

