@echo off
REM Create venv (optional but recommended)
if not exist .venv (
  py -3 -m venv .venv
)
call .venv\Scripts\activate

pip install --upgrade pip
pip install pyinstaller -r requirements.txt

REM Build single-file, windowed exe
pyinstaller --noconfirm --onefile --windowed ^
  --name HumanAutoTyper ^
  --add-data "README.md;." ^
  human_autotyper.py

echo.
echo Build complete. Find HumanAutoTyper.exe in the dist folder.
pause