#!/bin/sh
set -eu

DB_SECRET="/run/secrets/actas_app_password"
JWT_SECRET_FILE="/run/secrets/actas_jwt_secret"

for secret in "$DB_SECRET" "$JWT_SECRET_FILE"; do
    if [ ! -s "$secret" ] || [ ! -r "$secret" ]; then
        echo "ERROR: falta un secreto o no tiene permisos de lectura." >&2
        exit 1
    fi
done

export DB_PASSWORD="$(cat "$DB_SECRET")"
export JWT_SECRET="$(cat "$JWT_SECRET_FILE")"

exec "$@"