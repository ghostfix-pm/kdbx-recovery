#!/usr/bin/env bash
# ============================================================
#  recuperar_kdbx.sh — Recuperación de bases KeePass (.kdbx)
#  borradas de un disco ext4: carving de firmas + minado del
#  journal (JBD2).
#
#  El disco analizado se abre SOLO LECTURA (los scripts Python
#  lo abren en modo 'rb'); lo único que se escribe es en el
#  directorio de salida que usted elija.
#
#  Uso:
#    ./recuperar_kdbx.sh              → se eleva solo con sudo
#    sudo ./recuperar_kdbx.sh         → directamente como root
#    (sin sudo ni sesión gráfica → cada comando pedirá pkexec)
# ============================================================
set -u
umask 077

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROYECTO="$(dirname "$DIR")"
if [ "$#" -eq 0 ] && [ -t 0 ]; then
  exec python3 "$PROYECTO/recuperar"
fi
DISP=""
SALIDA=""
TODOS=""
NO_VALIDAR=0
FORZAR_RW=0

uso(){
  cat <<'EOF'
Uso:
  recuperar_kdbx.sh                         # asistente interactivo
  recuperar_kdbx.sh --dispositivo DEV --salida DIR [--todos] [--no-validar]

Opciones:
  --dispositivo DEV   partición ext4 o imagen forense
  --salida DIR        destino en otro disco
  --todos             guardar también candidatos cortados/parciales
  --no-validar        no preguntar por validación con KeePassXC
  --forzar-montado-rw permitir, bajo responsabilidad, una fuente montada rw
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --dispositivo) [ $# -ge 2 ] || { echo "Falta valor para $1" >&2; exit 2; }; DISP="$2"; shift 2 ;;
    --salida) [ $# -ge 2 ] || { echo "Falta valor para $1" >&2; exit 2; }; SALIDA="$2"; shift 2 ;;
    --todos) TODOS="--todos"; shift ;;
    --no-validar) NO_VALIDAR=1; shift ;;
    --forzar-montado-rw) FORZAR_RW=1; shift ;;
    -h|--help) uso; exit 0 ;;
    *) echo "Opción desconocida: $1" >&2; uso >&2; exit 2 ;;
  esac
done

# ------------------------------------------------ utilidades de color
c(){ printf '\033[1;36m%s\033[0m\n' "$*"; }
g(){ printf '\033[1;32m%s\033[0m\n' "$*"; }
r(){ printf '\033[1;31m%s\033[0m\n' "$*"; }
y(){ printf '\033[1;33m%s\033[0m\n' "$*"; }
sep(){ printf '%s\n' "──────────────────────────────────────────────────"; }

# ------------------------------------------------ elevación a root
# Con sudo se re-eleva el script entero (FORENSE_SUDO=1 evita el
# bucle). Si no hay sudo, cada comando suelto usa pkexec.
if [ "${FORENSE_SUDO:-0}" != "1" ] && [ "$(id -u)" -ne 0 ] \
   && { [ -z "$DISP" ] || [ -b "$DISP" ] || [ ! -r "$DISP" ]; }; then
  if [ -t 0 ] && command -v sudo >/dev/null 2>&1; then
    echo "  → Re-ejecutando con sudo (se pedirá la contraseña)…"
    echo "    (para evitarlo: lance este script con sudo directamente)"
    reargs=()
    [ -n "$DISP" ] && reargs+=(--dispositivo "$DISP")
    [ -n "$SALIDA" ] && reargs+=(--salida "$SALIDA")
    [ -n "$TODOS" ] && reargs+=(--todos)
    [ "$NO_VALIDAR" -eq 1 ] && reargs+=(--no-validar)
    [ "$FORZAR_RW" -eq 1 ] && reargs+=(--forzar-montado-rw)
    sudo env FORENSE_SUDO=1 DISPLAY="${DISPLAY:-:0}" \
      XAUTHORITY="${XAUTHORITY:-}" bash "$0" "${reargs[@]}"
    exit $?
  fi
fi

soy_root(){ [ "$(id -u)" -eq 0 ]; }

# Ejecuta un comando con privilegios: directo si somos root,
# o pkexec (un solo comando) si somos usuario.
ejecutar(){
  if soy_root || { [ -n "${DISP:-}" ] && [ -r "$DISP" ]; }; then
    "$@"
  else
    command -v pkexec >/dev/null 2>&1 || {
      r "ERROR: hace falta root para leer el disco y no hay pkexec."
      return 1
    }
    pkexec env DISPLAY="${DISPLAY:-:0}" XAUTHORITY="${XAUTHORITY:-}" "$@"
  fi
}

# USB montado como destino por defecto, si no hay → carpeta del usuario
destino_defecto(){
  local d h
  for d in /run/media/*/*/; do
    [ -d "$d" ] || continue
    printf '%s' "$d"
    return 0
  done
  h="${HOME:-/tmp}"
  if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
    h="$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)"
    h="${h:-${HOME:-/tmp}}"
  fi
  printf '%s/recuperacion_kdbx' "$h"
}

# ------------------------------------------------------------- inicio
c "═══ RECUPERAR BASES KDBX (.kdbx) DE UN DISCO EXT4 ═══"
echo "Dos fases, ambas de solo lectura sobre el disco:"
echo "  1) carver de firmas KDBX  → candidatos/ + kdbx.csv"
echo "  2) minado del journal     → informe.txt + dirents_kdbx.txt + candidatos/"
y "El disco NO se monta, NO se escribe; solo se lee en modo 'rb'."
echo
echo "── Discos visibles en este equipo ──"
lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT,MODEL,TYPE 2>/dev/null | head -40
echo

if [ -z "$DISP" ]; then
  read -r -p "Dispositivo a analizar (p. ej. /dev/sdb2): " DISP || exit 0
fi
DISP="$(realpath -e -- "$DISP")" || exit 1
[ -n "$DISP" ] || { r "Sin dispositivo: cancelado."; exit 1; }
[ -e "$DISP" ] || { r "No existe: $DISP"; exit 1; }
if [ -b "$DISP" ]; then
  if [ ! -r "$DISP" ] && ! soy_root; then
    y "Aviso: sin permisos de lectura ahora; se pedirá privilegios en cada fase."
  fi
else
  y "Aviso: no es un dispositivo de bloques; se tratará como imagen/archivo."
fi

if [ -b "$DISP" ] && findmnt -rn -S "$DISP" -o OPTIONS 2>/dev/null \
     | grep -Eq '(^|,)rw(,|$)'; then
  if [ "$FORZAR_RW" -ne 1 ]; then
    r "PELIGRO: $DISP está montado en escritura (rw)."
    r "El sistema puede sobrescribir datos mientras se analizan."
    r "Desmóntelo o arranque desde un live-USB. Para asumir el riesgo:"
    r "  --forzar-montado-rw"
    exit 1
  fi
  y "ADVERTENCIA: continúa sobre una fuente montada rw por petición explícita."
fi

echo
echo "── Dispositivo elegido ──"
lsblk -f "$DISP" 2>/dev/null || lsblk -o NAME,SIZE,FSTYPE,FSAVAIL,FSUSE%,MOUNTPOINT "$DISP" 2>/dev/null
echo
if [ -t 0 ] && [ -z "${FORENSE_CONFIRMADO:-}" ]; then
  read -r -p "¿Es este el disco correcto (NO el del sistema)? [s/N]: " ok
  case "$ok" in
    s|S|si|Si|sí) ;;
    *) echo "Cancelado."; exit 0 ;;
  esac
fi

DEF_SALIDA="$(destino_defecto)"
echo
echo "── Directorio de salida (aquí se escribe TODO) ──"
if [ -z "$SALIDA" ]; then
  read -r -p "Destino [$DEF_SALIDA]: " SALIDA
fi
SALIDA="${SALIDA:-$DEF_SALIDA}"
if [ -z "$TODOS" ] && [ -t 0 ]; then
  read -r -p "¿Guardar también streams cortados/parciales? [s/N]: " t
  case "$t" in s|S|si|Si|sí) TODOS="--todos" ;; esac
fi

argumentos=(--dispositivo "$DISP" --salida "$SALIDA")
[ -z "$TODOS" ] || argumentos+=(--todos)
SALIDA="$(ejecutar python3 "$DIR/destino.py" "${argumentos[@]}")" || exit $?
rc2=0

# ------------------------------------------------- resumen
echo
sep
c "── Resultados ──"
[ -f "$SALIDA/kdbx.csv" ]       && g "Carver  → $SALIDA/kdbx.csv"
[ -d "$SALIDA/candidatos" ]     && g "Candidatos → $SALIDA/candidatos/ ($(ls -1 "$SALIDA/candidatos" 2>/dev/null | wc -l) ficheros)"
[ -f "$SALIDA/informe.txt" ]    && g "Minador → $SALIDA/informe.txt"
[ -f "$SALIDA/dirents_kdbx.txt" ] && g "Dirents → $SALIDA/dirents_kdbx.txt"
sep

# ------------------------------------------------- validación opcional
if [ "$NO_VALIDAR" -eq 0 ] && [ -d "$SALIDA/candidatos" ] \
   && [ -n "$(ls -A "$SALIDA/candidatos" 2>/dev/null)" ]; then
  echo
  c "── Validación real con KeePassXC (opcional) ──"
  y "Abre cada .kdbx con la contraseña que usted introduzca (sin eco)."
  y "No se hace fuerza bruta: solo se comprueba si la base abre."
  read -r -p "¿Validar AHORA los .kdbx de candidatos/? [S/n]: " v
  case "$v" in
    n|N) ;;
    *)
      # si estamos con sudo, validar como el usuario real (el snap
      # de KeePassXC no funciona como root)
      if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
        sudo -u "$SUDO_USER" env DISPLAY="${DISPLAY:-:0}" \
          XAUTHORITY="${XAUTHORITY:-}" \
          python3 "$PROYECTO/lib/validar_kdbx.py" --dir "$SALIDA/candidatos"
      else
        python3 "$PROYECTO/lib/validar_kdbx.py" --dir "$SALIDA/candidatos"
      fi
      rcv=$?
      echo
      if [ $rcv -eq 0 ]; then
        g "✅ Las bases ABRÍAN con esa contraseña → recuperación correcta."
      else
        y "⚠ Alguna no abrió (contraseña distinta, archivo parcial o no era suya)."
      fi
      ;;
  esac
fi

echo
g "Hecho. Recuerde: no use el disco analizado hasta terminar la recuperación."
exit "$rc2"
