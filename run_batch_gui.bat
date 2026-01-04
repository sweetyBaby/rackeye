@echo off
setlocal
pushd "%~dp0"
python run_batch_gui.py
popd
pause
