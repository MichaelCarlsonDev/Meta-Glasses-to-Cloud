@echo off
setlocal
where py >nul 2>nul
if errorlevel 1 goto use_python
py -3 "%~dp0batch.py" --remote "Meta to Google Drive:album/Meta Glasses" --delete-after-photos %*
exit /b %errorlevel%
:use_python
python "%~dp0batch.py" --remote "Meta to Google Drive:album/Meta Glasses" --delete-after-photos %*
exit /b %errorlevel%
