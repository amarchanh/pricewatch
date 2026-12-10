#!/bin/bash
# Para el panel de PriceWatch si está corriendo en segundo plano.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
PIDFILE="server.pid"

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  kill "$(cat "$PIDFILE")"
  rm -f "$PIDFILE"
  echo "PriceWatch parado."
else
  echo "No estaba corriendo (o no se lanzó con start_server.sh)."
  rm -f "$PIDFILE"
fi
