#!/usr/bin/env bash
#
# kodi-switch - prepina Kodi medzi Raspberry Pi a Macom.
#
# Stream Cinema / Webshare ucet znesie iba jedno prihlasene zariadenie naraz,
# takze tento skript garantuje, ze bezi vzdy len JEDNO Kodi:
# najprv druhe vypne, az potom to zvolene zapne.
#
#   ./kodi-switch.sh mac      # vypne Kodi na Pi, zapne na Macu
#   ./kodi-switch.sh pi       # vypne Kodi na Macu, zapne na Pi
#   ./kodi-switch.sh off      # vypne obe
#   ./kodi-switch.sh status   # ukaze kde co bezi
#
set -u

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
. "$SCRIPT_DIR/lib.sh"

usage() {
	cat <<-EOF
	Pouzitie: $(basename "$0") <mac|pi|off|status>

	  mac      vypne Kodi na Raspberry Pi a spusti ho na Macu
	  pi       ukonci Kodi na Macu a spusti ho na Raspberry Pi
	  off      vypne Kodi na oboch
	  status   vypise kde Kodi prave bezi

	Premenne prostredia:
	  PI_HOST   adresa Raspberry Pi (napr. 192.168.1.50 alebo libreelec.local)
	  PI_USER   pouzivatel na Pi (default: root)
	EOF
}

cmd_status() {
	resolve_pi_host >/dev/null 2>&1 || true

	printf 'Mac : '
	if mac_kodi_running; then
		printf '%sBEZI%s\n' "$C_GRN" "$C_OFF"
	else
		printf '%svypnute%s\n' "$C_DIM" "$C_OFF"
	fi

	printf 'Pi  : '
	if [ -z "$PI_HOST" ]; then
		printf '%snedostupne (nastav PI_HOST)%s\n' "$C_YEL" "$C_OFF"
	elif pi_kodi_running; then
		printf '%sBEZI%s  (%s)\n' "$C_GRN" "$C_OFF" "$PI_HOST"
	else
		printf '%svypnute%s  (%s)\n' "$C_DIM" "$C_OFF" "$PI_HOST"
	fi

	if mac_kodi_running && [ -n "$PI_HOST" ] && pi_kodi_running; then
		echo
		warn "Bezia OBE naraz - Stream Cinema to nema rado."
		warn "Spusti: $(basename "$0") mac   alebo   $(basename "$0") pi"
	fi
}

cmd_mac() {
	# Zamerne sa Kodi na Macu NESPUSTI, kym nevieme s istotou, ze na Pi je
	# vypnute. Nedostupne Pi = neoverena vylucnost = nespustame.
	if ! resolve_pi_host >/dev/null 2>&1; then
		err "Pi je nedostupne, takze neviem overit, ci tam Kodi bezi."
		err "Kodi na Macu preto nespustam - bezali by mozno obe naraz."
		echo
		dim "  Ak vies, ze Pi je vypnute, spusti Kodi rucne:  open -a Kodi"
		exit 1
	fi
	if pi_kodi_running; then
		pi_kodi_stop
	else
		ok "Kodi na Pi uz je vypnute."
	fi
	if mac_kodi_running; then
		ok "Kodi na Macu uz bezi."
	else
		mac_kodi_start
	fi
}

cmd_pi() {
	require_pi
	mac_kodi_stop
	if pi_kodi_running; then
		ok "Kodi na Pi uz bezi."
	else
		pi_kodi_start
	fi
}

cmd_off() {
	mac_kodi_stop
	if resolve_pi_host >/dev/null 2>&1 && pi_kodi_running; then
		pi_kodi_stop
	fi
	ok "Vsetko vypnute."
}

case "${1:-}" in
	mac)    cmd_mac ;;
	pi)     cmd_pi ;;
	off)    cmd_off ;;
	status) cmd_status ;;
	-h|--help|help|'') usage ;;
	*)      usage; exit 1 ;;
esac
