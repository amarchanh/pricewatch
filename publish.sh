#!/bin/bash
# Publica PriceWatch en GitHub y el panel CIFRADO en GitHub Pages.
#
#   ./publish.sh              -> genera el panel cifrado (pide usuario/contraseña), commit y push
#   ./publish.sh --remember   -> igual, y guarda la clave derivada en .site_key (ignorado por git)
#                                para que las siguientes veces no pida nada
#
# La primera vez crea el repositorio publico y activa Pages (necesita GitHub CLI: brew install gh
# y gh auth login; si no esta, te indica los pasos manuales).
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

OWNER="${PRICEWATCH_GH_USER:-amarchanh}"
REPO="${PRICEWATCH_GH_REPO:-pricewatch}"
BRANCH="main"
PAGES_URL="https://${OWNER}.github.io/${REPO}/"

command -v git >/dev/null || { echo "Falta git."; exit 1; }
command -v python3 >/dev/null || { echo "Falta python3."; exit 1; }

echo "1/4  Generando el panel cifrado…"
python3 site_builder.py "$@"

echo "2/4  Preparando el repositorio local…"
if [ ! -d .git ]; then
  git init -q
  git checkout -q -b "$BRANCH" 2>/dev/null || git branch -M "$BRANCH"
fi
if ! git config user.name >/dev/null 2>&1; then git config user.name "$OWNER"; fi
if ! git config user.email >/dev/null 2>&1; then git config user.email "${OWNER}@users.noreply.github.com"; fi
git add -A

# --- Salvaguardas: nada privado puede acabar en un repo publico ---
BAD="$(git diff --cached --name-only | grep -E '(^|/)(config|state)\.json$|(^|/)\.site_key$|^dashboard\.html$|^logs/|\.pid$|^backoff\.json$|^browser_(hosts|refresh)\.json$|^last_auto_run\.json$' || true)"
if [ -n "$BAD" ]; then
  echo "ABORTADO: estos archivos privados iban a subirse:"; echo "$BAD"
  echo "Revisa .gitignore."; exit 1
fi
TOPIC="$(python3 -c "import json;print(json.load(open('config.json')).get('notifications',{}).get('ntfy_topic',''))" 2>/dev/null || true)"
if [ -n "$TOPIC" ] && git grep --cached -q -F -- "$TOPIC"; then
  echo "ABORTADO: el tema de ntfy aparece en un archivo que iba a publicarse."; exit 1
fi

if git diff --cached --quiet; then
  echo "     Sin cambios que publicar."
else
  git commit -q -m "Publicar panel $(date '+%Y-%m-%d %H:%M')"
fi

echo "3/4  Subiendo a GitHub (${OWNER}/${REPO})…"
HAVE_GH=0
if command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then HAVE_GH=1; fi
if ! git remote get-url origin >/dev/null 2>&1; then
  if [ "$HAVE_GH" = 1 ]; then
    gh repo create "${OWNER}/${REPO}" --public --source=. --remote=origin \
      --description "PriceWatch: monitor de precios (panel cifrado en GitHub Pages)"
  else
    echo "     No encuentro GitHub CLI autenticado (brew install gh && gh auth login)."
    echo "     Crea a mano un repositorio PÚBLICO y VACÍO (sin README ni .gitignore):"
    echo "       https://github.com/new   → nombre: ${REPO}"
    read -r -p "     Pulsa Enter cuando esté creado… " _
    git remote add origin "https://github.com/${OWNER}/${REPO}.git"
  fi
fi
git push -u origin "$BRANCH"

echo "4/4  Activando GitHub Pages (rama ${BRANCH}, carpeta /docs)…"
if [ "$HAVE_GH" = 1 ]; then
  gh api -X POST "repos/${OWNER}/${REPO}/pages" -f "source[branch]=${BRANCH}" -f "source[path]=/docs" >/dev/null 2>&1 \
  || gh api -X PUT "repos/${OWNER}/${REPO}/pages" -f "source[branch]=${BRANCH}" -f "source[path]=/docs" >/dev/null 2>&1 \
  || echo "     (Ya estaba activo o no se pudo activar solo; si no carga: Settings → Pages → Deploy from a branch → ${BRANCH} /docs)"
else
  echo "     Actívalo a mano: https://github.com/${OWNER}/${REPO}/settings/pages"
  echo "     → Source: Deploy from a branch → Branch: ${BRANCH} → Folder: /docs → Save"
fi

echo
echo "Listo. Panel: ${PAGES_URL}  (la primera vez tarda 1-2 minutos en aparecer)"
