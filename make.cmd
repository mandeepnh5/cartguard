@echo off
rem Project tasks for Windows. A .cmd, so no PowerShell execution policy applies.
setlocal
cd /d "%~dp0"
if "%~1"=="" goto help
for %%T in (help install model console test eval report lint format check) do if /i "%~1"=="%%T" goto %%T
echo Unknown target: %~1
call :help
exit /b 2

:help
echo CartGuard - targets
echo   .\make install    install everything the project needs
echo   .\make model      build the Ollama model (not needed with Groq)
echo   .\make console    start talking to the shopping agent
echo   .\make test       run the tests (no key needed)
echo   .\make eval       compare the agent with and without its checks
echo   .\make report     summarise the saved results
echo   .\make lint       ruff check
echo   .\make format     ruff format
echo   .\make check      lint, format check and tests
exit /b 0

:install
uv sync
exit /b %errorlevel%

:model
ollama create scout -f Modelfile
exit /b %errorlevel%

:console
uv run python -m cart_guard console
exit /b %errorlevel%

:test
uv run pytest
exit /b %errorlevel%

:eval
uv run python evals/run_evals.py
exit /b %errorlevel%

:report
uv run python evals/run_evals.py --report
exit /b %errorlevel%

:lint
uv run ruff check .
exit /b %errorlevel%

:format
uv run ruff format .
exit /b %errorlevel%

:check
uv run ruff check . || exit /b 1
uv run ruff format --check . || exit /b 1
uv run pytest
exit /b %errorlevel%
