#!/usr/bin/env sh
# Production start command (Render, Railway, Fly, a VPS…). PORT is set by the host.
exec uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}"
