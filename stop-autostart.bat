@echo off
schtasks /End /TN "SecretSanta2026-V13"
schtasks /Change /TN "SecretSanta2026-V13" /DISABLE
pause
