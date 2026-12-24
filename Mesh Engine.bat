@echo off
rem Mesh Engine: double-click this file to open the Mesh launcher,
rem where you create a new game or open one, and edit it in Mesh Studio.
setlocal
set "PYTHONPATH=%~dp0;%PYTHONPATH%"

rem Mesh runs on Python 3.11 to 3.13 (3.13 when it's there), started through the Python launcher (py / pyw).
rem It starts without a console, so a package it can't load has to be said here.
set "RUNS="
set "FOUND="
for %%V in (3.13 3.12 3.11) do call :try %%V
if not defined RUNS goto missing

rem pyw runs it without a console window.
where pyw >nul 2>nul
if errorlevel 1 (
    start "Mesh Engine" py -%RUNS% -m engine.launcher
) else (
    start "" pyw -%RUNS% -m engine.launcher
)
exit /b 0

:try
if defined RUNS exit /b
py -%1 -c "import arcade, jsonschema, PIL" >nul 2>nul && set "RUNS=%1" && exit /b
if not defined FOUND py -%1 -c "pass" >nul 2>nul && set "FOUND=%1"
exit /b

:missing
echo.
if not defined FOUND goto nopython
echo Mesh Engine can't start with Python %FOUND%: a package it needs is missing or can't be loaded.
py -%FOUND% -c "import importlib.util as u; names = {'arcade': 'arcade', 'jsonschema': 'jsonschema', 'pillow': 'PIL'}; gone = [n for n in names if not u.find_spec(names[n])]; print('Missing: ' + ', '.join(gone)) if gone else [__import__(m) for m in names.values()]" && set "DO=install what it needs" || set "DO=repair it"
rem (pip leaves a damaged package as it is unless it is told to install it again)
set "AGAIN="
if "%DO%"=="repair it" set "AGAIN=--force-reinstall "
echo To %DO%, run:
echo   py -%FOUND% -m pip install %AGAIN%"arcade>=3,<4" "jsonschema>=4,<5" "pillow>=10,<12"
echo then open this file again.
goto end

:nopython
set "WHY=It asked the Python launcher (py) for each and found none."
where py >nul 2>nul || set "WHY=It starts Python through the Python launcher (py), which it can't find."
echo Mesh Engine needs Python 3.13, 3.12 or 3.11. %WHY%
echo Install Python 3.13 from https://www.python.org/downloads/ (with the "py" launcher),
echo then run:  py -3.13 -m pip install "arcade>=3,<4" "jsonschema>=4,<5" "pillow>=10,<12"

:end
echo.
pause
exit /b 1
