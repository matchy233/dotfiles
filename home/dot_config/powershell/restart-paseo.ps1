# Run by the PaseoRestart task (run_after_90-keep-paseo-daemon.py), so it runs in the desktop session.
& "$HOME/.local/bin/paseo.cmd" daemon stop
$session = (Get-Process -Id $PID).SessionId
$desktop = Get-Process Paseo -ErrorAction SilentlyContinue | Where-Object SessionId -eq $session
$desktop | Stop-Process -Force
$desktop | Wait-Process -Timeout 30 -ErrorAction SilentlyContinue
Start-Process "$env:LOCALAPPDATA/Programs/Paseo/Paseo.exe"
