@echo off
cd /d "%~dp0"
taskkill /f /im Loader.exe >nul 2>&1
py -m pip install -r requirements.txt || goto :end
py -m PyInstaller --clean --noconfirm --onefile --noconsole --icon logo.ico --hidden-import keyring.backends.Windows --name Loader --add-data "ui.html;." loader.py || goto :end
explorer dist
:end
pause
