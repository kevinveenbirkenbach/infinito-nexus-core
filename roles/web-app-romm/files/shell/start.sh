#!/usr/bin/env bash
set -euo pipefail

cd /backend
alembic upgrade head
python3 "$(dirname "${BASH_SOURCE[0]}")/admin_account.py"
exec env -u ROMM_ADMIN_PASSWORD /init
