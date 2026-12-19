#!/bin/sh
set -eu
exec python -m app.services.system.self_update_runner "$@"
