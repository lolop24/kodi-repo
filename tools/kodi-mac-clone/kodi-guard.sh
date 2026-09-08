#!/usr/bin/env bash
#
# kodi-guard - straznik vylucnosti Pi <-> Mac.
#
# Bezi na pozadi na Macu (cez launchd). Ked na Macu nabehne Kodi, vypne Kodi
# na Raspberry Pi. Pokial Kodi na Macu bezi, priebezne kontroluje, ci sa Kodi
# na Pi medzitym nespustilo (napr. po restarte Pi) a vypne ho.
#
# Vdaka tomu plati vylucnost aj vtedy, ked Kodi spustis priamo z Docku alebo
# Finderu, nie cez ./kodi-switch.sh.
#
#   ./kodi-guard.sh run     # bezi v popredi (na ladenie)
#
# Instaluje sa cez:  ./kodi-mac-clone.sh install-guard
#
set -u

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
. "$SCRIPT_DIR/lib.sh"

# ako casto sa pozera, ci na Macu bezi Kodi (lokalne, bez siete - lacne)
POLL_LOCAL="${GUARD_POLL_LOCAL:-5}"
# ako casto sa pocas behu Kodi na Macu preveruje aj Pi (cez SSH)
POLL_REMOTE="${GUARD_POLL_REMOTE:-60}"

glog() {
	printf '%s kodi-guard: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"
}

# Ked vylucnost nevieme zarucit, nech to pouzivatel VIDI - Kodi na Macu
# nezabijame, to by bolo prekvapive uprostred filmu.
notify() {
	osascript -e "display notification \"$1\" with title \"Kodi\"" >/dev/null 2>&1 || true
}

stop_pi_now() {
	if [ -z "$PI_HOST" ]; then
		glog "PI_HOST nie je nastavene - neviem koho vypnut"
		notify "Neviem overit Kodi na Pi: nie je nastavene PI_HOST."
		return 1
	fi
	if ! pi_reachable; then
		glog "Pi ($PI_HOST) je nedostupne - neoveril som, ci tam Kodi bezi"
		notify "Pi je nedostupne, nevedel som overit ci tam Kodi bezi."
		return 1
	fi
	# nazov systemd unitu sa lisi podla distribucie - zisti ho
	[ -n "$PI_KODI_SERVICE" ] || detect_pi_sudo >/dev/null 2>&1
	[ -n "$PI_KODI_SERVICE" ] || detect_pi_kodi_service

	if pi_kodi_running; then
		glog "Kodi bezi na Macu -> vypinam Kodi na serveri ($PI_HOST)"
		if [ -n "$PI_KODI_SERVICE" ]; then
			_cmd="${PI_SUDO}systemctl stop $PI_KODI_SERVICE"
		else
			_cmd="${PI_SUDO}pkill -TERM -x kodi.bin; ${PI_SUDO}pkill -TERM -x kodi; true"
		fi
		if pi_ssh_quiet "$_cmd" && ! pi_kodi_running; then
			glog "Kodi na serveri vypnute"
		else
			glog "CHYBA: Kodi na serveri sa nepodarilo vypnut ($_cmd)"
			notify "Kodi na serveri sa NEPODARILO vypnut - bezia obe naraz!"
			return 1
		fi
	fi
	return 0
}

cmd_run() {
	glog "startujem (Mac kazdych ${POLL_LOCAL}s, Pi kazdych ${POLL_REMOTE}s pocas behu)"

	_was_running=0
	_since_remote=0

	while :; do
		if mac_kodi_running; then
			if [ "$_was_running" = '0' ]; then
				glog "Kodi na Macu nabehlo"
				stop_pi_now || true
				_since_remote=0
			else
				_since_remote=$((_since_remote + POLL_LOCAL))
				if [ "$_since_remote" -ge "$POLL_REMOTE" ]; then
					_since_remote=0
					stop_pi_now || true
				fi
			fi
			_was_running=1
		else
			if [ "$_was_running" = '1' ]; then
				glog "Kodi na Macu skoncilo (Pi nechavam vypnute - zapnes ho cez kodi-switch.sh pi)"
			fi
			_was_running=0
			_since_remote=0
		fi
		sleep "$POLL_LOCAL"
	done
}

case "${1:-run}" in
	run) cmd_run ;;
	*)
		echo "Pouzitie: $(basename "$0") run"
		exit 1
		;;
esac
