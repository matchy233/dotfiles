@echo off
set "BUNDLED_CLI=%LOCALAPPDATA%\Programs\Paseo\resources\bin\paseo.cmd"
if not exist "%BUNDLED_CLI%" (
  echo Paseo CLI not found at %BUNDLED_CLI%; run chezmoi apply to install Paseo. 1>&2
  exit /b 1
)
call "%BUNDLED_CLI%" %*
exit /b %errorlevel%
