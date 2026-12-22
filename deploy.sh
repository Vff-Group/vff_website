#!/bin/bash
# Production deploy for vffgroup.in
# Usage on the server:  cd ~/vff_website && sh deploy.sh

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
BRANCH="${1:-main}"
VENV="${APP_DIR}/myprojectenv"

handle_error() {
    echo -e "${RED}Error: $1${NC}"
    exit 1
}

cd "$APP_DIR" || handle_error "Could not open $APP_DIR"

echo -e "${GREEN}==> Pulling ${BRANCH} in ${APP_DIR}${NC}"
git fetch origin || handle_error "git fetch failed"
git pull --ff-only origin "$BRANCH" || handle_error "git pull failed (refusing to overwrite local changes)"

if [ -x "${VENV}/bin/python" ]; then
    echo -e "${GREEN}==> Using venv ${VENV}${NC}"
    # Schema updates run on first dashboard login (ensure_schema).
    # Add collectstatic here only if you switch STATIC_ROOT off the repo static/ folder.
else
    echo -e "${YELLOW}Warning: ${VENV} not found, skipping venv checks${NC}"
fi

echo -e "${GREEN}==> Restarting gunicorn${NC}"
sudo systemctl restart gunicorn || handle_error "gunicorn restart failed"

echo -e "${GREEN}==> gunicorn status${NC}"
sudo systemctl status gunicorn --no-pager -l

echo -e "${GREEN}Deploy complete.${NC}"
echo "Site: https://vffgroup.in/admin_dashboard/"
