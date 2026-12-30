@echo off
cd /d "%~dp0"
taskkill /f /im NetworkHubServer.exe >nul 2>&1
py -m pip install -r requirements.txt || goto :end
py -m PyInstaller --clean --noconfirm --onefile --noconsole --icon logo.ico --name NetworkHubServer --distpath server server_gui.py || goto :end
echo Built NetworkHubServer.exe in the server folder, next to your .json files.
:end
pause
