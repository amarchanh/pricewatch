#!/bin/bash
# Arranca el panel de PriceWatch en segundo plano (sin bloquear la terminal).
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

PORT="${1:-8765}"
PIDFILE="server.pid"

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "Ya está corriendo (PID $(cat "$PIDFILE")). Panel: http://127.0.0.1:$PORT/"
  exit 0
fi

mkdir -p logs
nohup /usr/bin/python3 server.py --port "$PORT" --no-open \
  > logs/server.out.log 2> logs/server.err.log &
echo $! > "$PIDFILE"
sleep 1

if kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "PriceWatch arrancado en segundo plano (PID $(cat "$PIDFILE"))."
  echo "Panel: http://127.0.0.1:$PORT/"
  echo "Para pararlo: ./stop_server.sh"
else
  echo "No ha arrancado. Revisa logs/server.err.log:"
  cat logs/server.err.log
  rm -f "$PIDFILE"
  exit 1
fi
