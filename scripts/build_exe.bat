@echo off
REM Batch wrapper for Windows to build the Video Downloader executable
SETLOCAL ENABLEDELAYEDEXPANSION
SET SCRIPT_DIR=%~dp0
SET ROOT_DIR=%SCRIPT_DIR%\..\
cd /d %ROOT_DIR%

REM Check for Python
where python >nul 2>&1
IF ERRORLEVEL 1 (
	echo Python not found. Please install Python 3 and try again.
	exit /b 1
)

SET CHECKDEPS=false
SET INSTALLDEPS=false
FOR %%A IN (%*) DO (
	IF "%%A"=="--check-deps" SET CHECKDEPS=true
	IF "%%A"=="--install-deps" SET INSTALLDEPS=true
)

IF "%INSTALLDEPS%"=="true" (
	echo Installing requirements from requirements.txt...
	python -m pip install -r requirements.txt
) ELSE IF "%CHECKDEPS%"=="true" (
	echo Checking requirements from requirements.txt (no changes will be made)...
	python scripts\build_exe.py --check-deps
)

python scripts\build_exe.py %*
echo Build script completed. See dist\ for output.
ENDLOCAL
