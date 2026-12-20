@echo off
where /q python >nul 2>&1
if not errorlevel 1 goto :run_python
where /q python3 >nul 2>&1
if not errorlevel 1 goto :run_python3
git %*
exit /b %errorlevel%

:run_python
python "%~dp0chezmoi-git.py" %*
exit /b %errorlevel%

:run_python3
python3 "%~dp0chezmoi-git.py" %*
exit /b %errorlevel%
