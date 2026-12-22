#!/bin/sh
# Production deploy for vffgroup.in
# Usage on the server:  cd ~/vff_website && sh deploy.sh

set -eu

APP_DIR=$(cd "$(dirname "$0")" && pwd)
BRANCH="${1:-main}"
VENV="${APP_DIR}/myprojectenv"

fail() {
    printf 'Error: %s\n' "$1" >&2
    exit 1
}

cd "$APP_DIR" || fail "Could not open $APP_DIR"

printf '==> Pulling %s in %s\n' "$BRANCH" "$APP_DIR"
git fetch origin || fail "git fetch failed"
git pull --ff-only origin "$BRANCH" || fail "git pull failed (refusing to overwrite local changes)"

if [ -x "${VENV}/bin/python" ]; then
    printf '==> Using venv %s\n' "$VENV"
else
    printf 'Warning: %s not found, skipping venv checks\n' "$VENV"
fi

printf '==> Restarting gunicorn\n'
sudo systemctl restart gunicorn || fail "gunicorn restart failed"

printf '==> gunicorn status\n'
sudo systemctl status gunicorn --no-pager -l

printf '==> Checking nginx config\n'
sudo nginx -t || fail "nginx config test failed"

printf '==> Reloading nginx\n'
sudo systemctl reload nginx || fail "nginx reload failed"

printf '==> nginx status\n'
sudo systemctl status nginx --no-pager -l

printf 'Deploy complete.\n'
printf 'Site: https://vffgroup.in/admin_dashboard/\n'
