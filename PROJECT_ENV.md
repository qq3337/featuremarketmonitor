# Project Environment Notes

- Python executable path: `D:\Python\Python311\python.exe`

## Usage examples

- Install dependencies:
  `D:\Python\Python311\python.exe -m pip install -r requirements.txt`
- Run monitor:
  `D:\Python\Python311\python.exe market_monitor.py`

- Runtime data directory:
  `data\` (under current project directory)

- Go executable path: V:\tools\develop\go\go1.25.6.windows-amd64\go\bin\go.exe

## Bundled CTP executable

- Preferred runtime binary (no Go required): `bin\iron_ore_ctp.exe`
- Fallback binary path: `..\trend_analysis\src\iron_ore_ctp\iron_ore_ctp.exe`

## Go cgo Toolchain (Windows)

- Recommended compilers for Go cgo on this machine:
  - `D:\cygwin64\bin\x86_64-w64-mingw32-gcc.exe`
  - `D:\cygwin64\bin\x86_64-w64-mingw32-g++.exe`
- Quick commands:
  - Check: `check_go_toolchain.bat`
  - Fix: `fix_go_toolchain.bat`
