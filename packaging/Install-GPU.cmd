@echo off
"%~dp0runtime\python\python.exe" -B -I -S "%~dp0_internal\packaging\gpu.py" %*
exit /b %errorlevel%
