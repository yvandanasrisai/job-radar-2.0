@echo off
REM ============================================================================
REM JobRadar outreach cycle - headless local Claude Code session (nightly 21:00).
REM Creates Gmail DRAFTS for today's Tier A applied jobs. Never sends. Never
REM automates LinkedIn. This file does nothing until YOU schedule it.
REM ============================================================================
set PYTHONIOENCODING=utf-8
cd /d C:\JobRadar
type C:\JobRadar\scheduled_prompts\outreach_cycle.md | claude -p --allowedTools "Bash Read Write Edit" >> C:\JobRadar\outreach_cycle.log 2>&1
