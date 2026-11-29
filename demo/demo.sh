#!/usr/bin/env bash
# Arranca el limpiador en un puerto de prueba, le pasa dos textos y lo para.
# Uso: PYTHON=<venv>/bin/python demo/demo.sh     (por defecto, python3 del PATH)
# LIMPIADOR_PUERTO cambia el puerto (8799) y DEMO_ESPERA, los segundos que espera a que el
# servicio cargue el modelo (120). Si el servicio no arranca, enseña su registro y sale con 1.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
PUERTO=${LIMPIADOR_PUERTO:-8799}
ESPERA=${DEMO_ESPERA:-120}
URL="http://127.0.0.1:$PUERTO"

command -v "$PY" >/dev/null || { echo "No encuentro $PY (pásale PYTHON=<venv>/bin/python)." >&2; exit 2; }
if curl -s -o /dev/null "$URL/salud" 2>/dev/null; then
  echo "Ya hay algo escuchando en el puerto $PUERTO; usa otro con LIMPIADOR_PUERTO=<puerto>." >&2
  exit 2
fi

REGISTRO=$(mktemp)
LIMPIADOR_PUERTO=$PUERTO "$PY" limpiador.py 2>"$REGISTRO" &
PID=$!
trap 'kill $PID 2>/dev/null || true; rm -f "$REGISTRO"' EXIT

no_arranca() {  # $1 = motivo
  echo "El limpiador no ha arrancado: $1. Últimas líneas de su registro:" >&2
  tail -n 20 "$REGISTRO" >&2 || true
  exit 1
}
listo=0
for _ in $(seq 1 "$ESPERA"); do
  if curl -sf "$URL/salud" >/dev/null 2>&1; then listo=1; break; fi
  kill -0 "$PID" 2>/dev/null || no_arranca "el proceso ha terminado"
  sleep 1
done
[ "$listo" -eq 1 ] || no_arranca "no responde tras ${ESPERA} s (súbelo con DEMO_ESPERA=<segundos>)"

echo "\$ curl -s $URL/salud"
curl -s "$URL/salud"; echo
echo

pedir() {  # $1 = JSON de entrada
  echo "\$ curl -s $URL/limpiar -d '$1'"
  curl -sS "$URL/limpiar" -H 'Content-Type: application/json' -d "$1" | "$PY" -c \
    'import json,sys; print(json.dumps(json.load(sys.stdin), ensure_ascii=False, indent=2))'
  echo
}

pedir '{"texto": "Hola, soy Marta Puig de Fusteria Can Roca, de Olot. Mi móvil es el 612 34 56 78 y mi correo marta@puig.cat. El taller está en Carrer Major 14, Banyoles. DNI 12345678Z."}'
pedir '{"texto": "Ha llamado Joan Serra por la factura de 1.200 €; dice que le paguemos al IBAN ES91 2100 0418 4502 0005 1332.", "conocidos": ["Joan Serra"]}'

echo "\$ curl -s -o /dev/null -w '%{http_code}' $URL/limpiar -d '{\"texto\": 1}'"
curl -s -o /dev/null -w '%{http_code}\n' "$URL/limpiar" -H 'Content-Type: application/json' -d '{"texto": 1}'
