@echo off
setlocal
cd /d "%~dp0acestep" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo ACE-Step Python environment is missing.
    pause
    exit /b 1
)
set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"
set "PATH=%~dp0.tools\ffmpeg;%PATH%"
set "GRADIO_ANALYTICS_ENABLED=False"
set "ACESTEP_COMPILE_MODEL=false"
set "ACESTEP_AUDIO_FORMAT=flac"
set "ACESTEP_GPU_FIRST=1"
set "ACESTEP_LM_CUDA_GRAPH=1"
set "ACESTEP_CHECKPOINTS_DIR=%CD%\checkpoints"
set "HF_HOME=%~dp0.tools\hf-cache"
set "MODELSCOPE_CACHE=%~dp0.tools\modelscope-cache"
set "GRADIO_TEMP_DIR=%CD%\gradio_outputs\cache"
set "MPLCONFIGDIR=%~dp0.tools\matplotlib"
set "OMP_NUM_THREADS=6"
set "MKL_NUM_THREADS=6"
set "INIT_LM=true"
if /I "%~1"=="fast" set "INIT_LM=false"
if /I "%~1"=="legacy" goto legacy
cd /d "%~dp0" || exit /b 1
"acestep\.venv\Scripts\python.exe" -m studio.server
goto finished

:legacy
".venv\Scripts\python.exe" -m acestep.acestep_v15_pipeline ^
    --server-name 127.0.0.1 --port 7860 --language zh --device cuda ^
    --init_service true --config_path acestep-v15-turbo ^
    --init_llm %INIT_LM% --lm_model_path acestep-5Hz-lm-0.6B --backend pt ^
    --offload_to_cpu false --offload_dit_to_cpu false ^
    --quantization int8_weight_only --batch_size 1 --download-source modelscope

:finished
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" pause
exit /b %EXIT_CODE%
