# shellcheck shell=bash
# Spolocne funkcie pre kodi-mac-clone.
# Pisane pre bash 3.2 (default na macOS) - ziadne asociativne polia, ziadny mapfile.

set -o pipefail

PI_USER="${PI_USER:-root}"
PI_HOST="${PI_HOST:-}"
PI_PORT="${PI_PORT:-22}"
PI_KODI_HOME="${PI_KODI_HOME:-/storage/.kodi}"

MAC_KODI_APP="${MAC_KODI_APP:-/Applications/Kodi.app}"
MAC_KODI_HOME="${MAC_KODI_HOME:-$HOME/Library/Application Support/Kodi}"

SC_ADDON_ID="plugin.video.stream-cinema"

# ---------------------------------------------------------------- vypis -----

_tty_colors() {
	if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
		C_RED=$'\033[31m'; C_GRN=$'\033[32m'; C_YEL=$'\033[33m'
		C_BLU=$'\033[34m'; C_DIM=$'\033[2m'; C_OFF=$'\033[0m'
	else
		C_RED=''; C_GRN=''; C_YEL=''; C_BLU=''; C_DIM=''; C_OFF=''
	fi
}
_tty_colors

say()  { printf '%s==>%s %s\n' "$C_BLU" "$C_OFF" "$*"; }
ok()   { printf '%s  ok%s %s\n' "$C_GRN" "$C_OFF" "$*"; }
warn() { printf '%s  !!%s %s\n' "$C_YEL" "$C_OFF" "$*" >&2; }
err()  { printf '%s chyba%s %s\n' "$C_RED" "$C_OFF" "$*" >&2; }
die()  { err "$*"; exit 1; }
dim()  { printf '%s%s%s\n' "$C_DIM" "$*" "$C_OFF"; }

confirm() {
	# confirm "otazka" -> 0 ak ano
	if [ -n "${ASSUME_YES:-}" ]; then return 0; fi
	printf '%s [a/N] ' "$1"
	read -r _answer
	case "$_answer" in
		a|A|y|Y|ano|ANO|yes|YES) return 0 ;;
		*) return 1 ;;
	esac
}

# ------------------------------------------------------------------ ssh -----

# Kandidati na hostname Pi, ak PI_HOST nie je nastaveny.
PI_HOST_CANDIDATES="libreelec.local LibreELEC.local kodi.local raspberrypi.local"

ssh_opts() {
	printf '%s' "-p $PI_PORT -o ConnectTimeout=6 -o StrictHostKeyChecking=accept-new"
}

# pi_ssh - interaktivne (moze pytat heslo), stdin ide na Pi
pi_ssh() {
	# shellcheck disable=SC2046
	ssh $(ssh_opts) "$PI_USER@$PI_HOST" "$@"
}

# pi_ssh_quiet - bez hesla, bez stderr a s -n, aby NIKDY necital stdin.
# Bez -n by ssh vnutri rury zhltlo data, ktore patria dalsiemu prikazu.
pi_ssh_quiet() {
	# shellcheck disable=SC2046
	ssh -n $(ssh_opts) -o BatchMode=yes "$PI_USER@$PI_HOST" "$@" 2>/dev/null
}

# pi_ssh_stdin - bez hesla, ale stdin sa posiela na Pi (pre run_py a spol.)
pi_ssh_stdin() {
	# shellcheck disable=SC2046
	ssh $(ssh_opts) -o BatchMode=yes "$PI_USER@$PI_HOST" "$@"
}

pi_scp() {
	# shellcheck disable=SC2046
	scp -q -P "$PI_PORT" -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new "$@"
}

pi_reachable() {
	pi_ssh_quiet 'echo __ok__' 2>/dev/null | grep -q '__ok__'
}

resolve_pi_host() {
	if [ -n "$PI_HOST" ]; then
		if pi_reachable; then
			ok "Pi: $PI_USER@$PI_HOST"
			return 0
		fi
		warn "Na $PI_HOST sa neda prihlasit bez hesla (alebo je nedostupny)."
		return 1
	fi

	say "Hladam Raspberry Pi na sieti..."
	for _cand in $PI_HOST_CANDIDATES; do
		PI_HOST="$_cand"
		if pi_reachable; then
			ok "Najdene: $PI_USER@$PI_HOST"
			return 0
		fi
	done
	PI_HOST=''
	return 1
}

require_pi() {
	if resolve_pi_host; then return 0; fi
	cat >&2 <<-EOF

	Nepodarilo sa spojit s Raspberry Pi bez hesla.

	Nastav adresu a skopiruj SSH kluc (staci raz):

	    export PI_HOST=192.168.1.xxx        # alebo libreelec.local
	    ./kodi-mac-clone.sh setup-ssh

	Ak nevies IP adresu Pi, najdes ju v LibreELEC:
	    Settings -> LibreELEC -> Network -> (IP adresa)
	SSH musi byt zapnuty:
	    Settings -> LibreELEC -> Services -> Enable SSH

	EOF
	exit 1
}

# ------------------------------------------------------------- python3 ------
# Vsetko XML sa parsuje v Pythone. Prednostne na Pi (LibreELEC ma python3
# vzdy), aby macOS nemusel mat nainstalovane Command Line Tools. Ak by na Pi
# python3 chybal, pouzije sa lokalny.

PY_MODE=''

detect_python() {
	[ -n "$PY_MODE" ] && return 0
	if [ -n "$PI_HOST" ] && pi_ssh_quiet 'python3 -c "import xml.etree.ElementTree"' >/dev/null 2>&1; then
		PY_MODE='remote'
	elif command -v python3 >/dev/null 2>&1 && python3 -c 'import xml.etree.ElementTree' >/dev/null 2>&1; then
		PY_MODE='local'
		dim "  (python3 sa berie z Macu)"
	else
		die "Potrebujem python3 (na Pi alebo na Macu). Na Macu: xcode-select --install"
	fi
	return 0
}

sh_quote() {
	# obali retazec do jednoduchych uvodzoviek bezpecnych pre /bin/sh
	printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

# run_py <program> [args...]   -- data prichadzaju cez stdin, vysledok na stdout
run_py() {
	_prog="$1"; shift
	detect_python
	if [ "$PY_MODE" = 'local' ]; then
		python3 -c "$_prog" "$@"
	else
		_cmd="python3 -c $(sh_quote "$_prog")"
		for _a in "$@"; do
			_cmd="$_cmd $(sh_quote "$_a")"
		done
		pi_ssh_stdin "$_cmd"
	fi
}

pi_has_python3() {
	pi_ssh_quiet 'python3 -c "import sys"' >/dev/null 2>&1
}

# pi_run_py - Python, ktory MUSI bezat na Pi (lebo tam cita subory).
pi_run_py() {
	_prog="$1"; shift
	_cmd="python3 -c $(sh_quote "$_prog")"
	for _a in "$@"; do
		_cmd="$_cmd $(sh_quote "$_a")"
	done
	pi_ssh_stdin "$_cmd"
}

# ------------------------------------------------- citanie Kodi settings ----
# Kodi 19+ zapisuje  <setting id="x">hodnota</setting>
# starsie Kodi       <setting id="x" value="hodnota" />
# Obidva tvary vieme precitat. XML entity (&amp; a spol.) rozbali parser sam.

PY_READ_SETTING='
import sys, xml.etree.ElementTree as ET
want = sys.argv[1:]
data = sys.stdin.buffer.read()
if not data.strip():
    sys.exit(3)
try:
    root = ET.fromstring(data)
except Exception as e:
    sys.stderr.write("settings.xml sa neda precitat: %s\n" % e)
    sys.exit(2)
found = {}
for el in root.iter("setting"):
    sid = el.get("id")
    if not sid:
        continue
    val = el.get("value")
    if val is None:
        val = el.text or ""
    found[sid] = val
for w in want:
    sys.stdout.write("%s\t%s\n" % (w, found.get(w, "")))
'

read_settings() {
	# read_settings <cesta-settings.xml-na-Pi> <id> [id...]
	# vypise riadky "id<TAB>hodnota"
	_path="$1"; shift
	pi_ssh_quiet "cat $(sh_quote "$_path")" | run_py "$PY_READ_SETTING" "$@"
}

first_nonempty_setting() {
	# first_nonempty_setting <subor-s-riadkami id\thodnota> <id> [id...]
	_file="$1"; shift
	for _id in "$@"; do
		_v=$(awk -F'\t' -v k="$_id" '$1==k {sub(/^[^\t]*\t/,""); print; exit}' "$_file")
		if [ -n "$_v" ]; then
			printf '%s' "$_v"
			return 0
		fi
	done
	return 1
}

# ------------------------------------------------------- stav Kodi ----------

mac_kodi_running() {
	pgrep -x Kodi >/dev/null 2>&1
}

pi_kodi_running() {
	[ "$(pi_ssh_quiet 'systemctl is-active kodi 2>/dev/null || echo unknown' | tr -d '\r')" = "active" ]
}

# POZOR: `killall kodi.bin` na LibreELEC NEFUNGUJE - kodi.service ma
# Restart=always s RestartSec=2, takze Kodi sa o dve sekundy vrati.
# Iba `systemctl stop` je z Restart= vynimkou.
pi_kodi_stop() {
	say "Zastavujem Kodi na Pi..."
	pi_ssh_quiet 'systemctl stop kodi' || die "Nepodarilo sa zastavit Kodi na Pi."
	# Prikaz sa vrati skor, nez je Kodi naozaj prec: ExecStop poslie SIGTERM
	# a TimeoutStopSec je 30 s. Pocas toho Kodi este zapisuje guisettings.xml
	# a SQLite databazy, takze do profilu sa nesmie sahat.
	_n=0
	while pi_kodi_running; do
		_n=$((_n + 1))
		[ "$_n" -gt 45 ] && die "Kodi na Pi sa nezastavilo ani po 45 s."
		sleep 1
	done
	# male docasne okno na doflushnutie diskovych zapisov
	sleep 2
	ok "Kodi na Pi je vypnute."
}

pi_kodi_start() {
	say "Spustam Kodi na Pi..."
	pi_ssh 'systemctl start kodi' || die "Nepodarilo sa spustit Kodi na Pi."
	ok "Kodi na Pi bezi."
}

mac_kodi_stop() {
	if ! mac_kodi_running; then
		return 0
	fi
	say "Ukoncujem Kodi na Macu..."
	osascript -e 'tell application "Kodi" to quit' >/dev/null 2>&1 || true
	_n=0
	while mac_kodi_running; do
		_n=$((_n + 1))
		if [ "$_n" -gt 20 ]; then
			warn "Kodi neodpoveda, ukoncujem natvrdo."
			pkill -x Kodi >/dev/null 2>&1 || true
			sleep 2
			break
		fi
		sleep 1
	done
	if mac_kodi_running; then
		die "Kodi na Macu sa neda ukoncit."
	fi
	ok "Kodi na Macu je vypnute."
}

mac_kodi_start() {
	[ -d "$MAC_KODI_APP" ] || die "Kodi nie je nainstalovane ($MAC_KODI_APP). Spusti: ./kodi-mac-clone.sh install"
	say "Spustam Kodi na Macu..."
	open -a "$MAC_KODI_APP"
	ok "Kodi na Macu bezi."
}
