# Generates (once) the BOINC GUI RPC password and exports it to the containers.
# Sourced by Umbrel; do not add a shebang, exit, cd or shell options here.
APP_BOINC_UMBREL_DATA_ROOT="${EXPORTS_APP_DATA_DIR:-${EXPORTS_APP_DIR}/data}"
APP_BOINC_UMBREL_SECRET_DIR="${APP_BOINC_UMBREL_DATA_ROOT}/secrets"
APP_BOINC_UMBREL_SECRET_FILE="${APP_BOINC_UMBREL_SECRET_DIR}/gui_rpc_password"
if ! (umask 077 && install -d -m 700 "${APP_BOINC_UMBREL_SECRET_DIR}" && test -s "${APP_BOINC_UMBREL_SECRET_FILE}"); then
    APP_BOINC_UMBREL_RPC_PASSWORD="$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
    (umask 077 && printf '%s\n' "${APP_BOINC_UMBREL_RPC_PASSWORD}" > "${APP_BOINC_UMBREL_SECRET_FILE}")
else
    APP_BOINC_UMBREL_RPC_PASSWORD="$(tr -d '\n' < "${APP_BOINC_UMBREL_SECRET_FILE}")"
fi
export APP_BOINC_UMBREL_RPC_PASSWORD
