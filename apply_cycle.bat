@echo off
REM ============================================================================
REM JobRadar apply cycle - headless local Claude Code session (Max subscription).
REM Turns queued jobs into READY tailored resumes. Does NOT auto-submit.
REM
REM Permission model: scoped --allowedTools (no blanket bypass). If a cycle stalls
REM waiting on a command outside this list, add it here or switch to your preferred
REM permission mode. This file does nothing until YOU schedule it.
REM ============================================================================
set PYTHONIOENCODING=utf-8
cd /d C:\JobRadar
type C:\JobRadar\scheduled_prompts\apply_cycle.md | claude -p --allowedTools "Bash Read Write Edit" >> C:\JobRadar\apply_cycle.log 2>&1
