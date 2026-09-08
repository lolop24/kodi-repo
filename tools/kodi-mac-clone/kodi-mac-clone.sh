#!/usr/bin/env bash
#
# kodi-mac-clone - spravi na Macu rovnake Kodi ako mas na Raspberry Pi.
#
# Spusta sa NA MACU. Cez SSH si vytiahne z Pi verziu Kodi, doplnky a
# nastavenia, nainstaluje rovnaku verziu Kodi na Mac a prenesie profil.
#
# Pouzitie:
#   ./kodi-mac-clone.sh setup-ssh   # jednorazovo: skopiruje SSH kluc na Pi
#   ./kodi-mac-clone.sh info        # co je na Pi (verzia Kodi, skin, doplnky)
#   ./kodi-mac-clone.sh creds       # prihlasovacie meno + heslo Stream Cinema
#   ./kodi-mac-clone.sh install     # nainstaluje na Mac rovnaku verziu Kodi
#   ./kodi-mac-clone.sh sync        # prenesie doplnky a nastavenia z Pi
#   ./kodi-mac-clone.sh all         # info + install + sync
#   ./kodi-mac-clone.sh uuid        # zrovna system.uuid s Pi + zalohuje ho
#
set -u

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
. "$SCRIPT_DIR/lib.sh"

WORK_DIR="${TMPDIR:-/tmp}/kodi-mac-clone.$$"
cleanup() { rm -rf "$WORK_DIR"; }
trap cleanup EXIT INT TERM
mkdir -p "$WORK_DIR"

# ============================================================ setup-ssh =====

cmd_setup_ssh() {
	if [ -z "$PI_HOST" ]; then
		printf 'Adresa servera s Kodi (napr. 192.168.1.50): '
		read -r PI_HOST
		[ -n "$PI_HOST" ] || die "Bez adresy to nepojde."
	fi
	if [ -z "$PI_USER" ]; then
		printf 'SSH meno [ubuntu]: '
		read -r PI_USER
		[ -n "$PI_USER" ] || PI_USER='ubuntu'
	fi

	if [ ! -f "$HOME/.ssh/id_ed25519.pub" ] && [ ! -f "$HOME/.ssh/id_rsa.pub" ]; then
		say "Vytvaram SSH kluc..."
		ssh-keygen -t ed25519 -N '' -f "$HOME/.ssh/id_ed25519" || die "ssh-keygen zlyhal."
	fi

	say "Kopirujem kluc na $PI_USER@$PI_HOST (heslo LibreELEC je standardne 'libreelec')..."
	if command -v ssh-copy-id >/dev/null 2>&1; then
		ssh-copy-id -p "$PI_PORT" "$PI_USER@$PI_HOST" || die "ssh-copy-id zlyhal."
	else
		_key="$HOME/.ssh/id_ed25519.pub"
		[ -f "$_key" ] || _key="$HOME/.ssh/id_rsa.pub"
		# shellcheck disable=SC2046
		ssh $(ssh_opts) "$PI_USER@$PI_HOST" \
			'mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys' \
			< "$_key" || die "Nepodarilo sa nahrat kluc."
	fi

	pi_reachable || die "Kluc sa nahral, ale prihlasenie stale nejde."

	ok "Prihlasenie bez hesla funguje."
	echo
	say "Zistujem, ako je Kodi na serveri nastavene..."
	detect_pi_env || true
	pi_env_summary

	if [ -z "$PI_KODI_SERVICE" ]; then
		echo
		warn "Kodi tam nebezi ako systemd sluzba, takze ho odtialto neviem"
		warn "zapinat ani vypinat - a na tom stoji cela vylucnost Pi/Mac."
		warn "Ak ho spustas inak (napr. z desktop session), povedz mi ako,"
		warn "alebo nastav nazov unitu rucne:  export PI_KODI_SERVICE=nieco.service"
	fi

	echo
	dim "Tip: uloz si to natrvalo do ~/.zshrc:"
	dim "  echo 'export PI_HOST=$PI_HOST' >> ~/.zshrc"
	dim "  echo 'export PI_USER=$PI_USER' >> ~/.zshrc"
}

# ================================================================= info =====

PI_KODI_VERSION=''      # napr. 21.2
PI_KODI_MAJOR=''        # napr. 21
PI_OS_NAME=''

detect_pi_kodi_version() {
	[ -n "$PI_KODI_VERSION" ] && return 0

	# 1) samotna binarka - funguje aj ked Kodi bezi, netreba GUI ani log.
	#    Vypise: "Kodi Media Center 21.2 (21.2.0) Git:20240915-a1b2c3d4"
	#    Cesta sa lisi: Ubuntu ma `kodi` v PATH, LibreELEC /usr/lib/kodi/kodi.bin.
	PI_KODI_VERSION=$(pi_ssh_quiet '
		for b in kodi /usr/lib/kodi/kodi.bin /usr/lib/*/kodi/kodi.bin \
		         /usr/bin/kodi-standalone /usr/lib/kodi/kodi-x11 /usr/lib/kodi/kodi-gbm; do
			command -v "$b" >/dev/null 2>&1 || [ -x "$b" ] || continue
			out=$("$b" --version 2>/dev/null) || continue
			[ -n "$out" ] && { printf "%s\n" "$out"; exit 0; }
		done
	' | sed -n 's/^Kodi Media Center \([0-9][0-9]*\.[0-9][0-9]*\).*/\1/p' | head -n 1 | tr -d '\r')

	# 1b) balickovy manazer (Ubuntu) - napr. "2:21.2+dfsg-1"
	if [ -z "$PI_KODI_VERSION" ]; then
		PI_KODI_VERSION=$(pi_ssh_quiet "dpkg-query -W -f='\${Version}' kodi 2>/dev/null" \
			| sed -n 's/.*[:]\{0,1\}\([0-9][0-9]*\.[0-9][0-9]*\).*/\1/p' | head -n 1 | tr -d '\r')
	fi

	# 2) hlavicka v kodi.log. Verzia obsahuje vnorene zatvorky:
	#    "Starting Kodi (21.2 (21.2.0) Git:...). Platform: Linux ARM 64-bit"
	#    - preto sa kotvime na zaciatok, nie na prvu zatvorku.
	if [ -z "$PI_KODI_VERSION" ]; then
		for _log in kodi.log kodi.old.log; do
			PI_KODI_VERSION=$(pi_ssh_quiet "head -n 60 $PI_KODI_HOME/temp/$_log 2>/dev/null" \
				| sed -n 's/.*Starting Kodi (\([0-9][0-9]*\.[0-9][0-9]*\).*/\1/p' \
				| head -n 1 | tr -d '\r')
			[ -n "$PI_KODI_VERSION" ] && break
		done
	fi

	# 3) posledna moznost a IBA na LibreELEC: odhad z verzie distribucie.
	#    Na Ubuntu to nedava zmysel - tam verzia systemu o Kodi nehovori nic.
	if [ -z "$PI_KODI_VERSION" ] && [ "$PI_OS_ID" = 'libreelec' ]; then
		_le=$(pi_ssh_quiet 'sed -n "s/^VERSION_ID=\"\{0,1\}\([0-9][0-9]*\).*/\1/p" /etc/os-release' | head -n 1 | tr -d '\r')
		case "$_le" in
			10) PI_KODI_VERSION='19' ;;
			11) PI_KODI_VERSION='20' ;;
			12) PI_KODI_VERSION='21' ;;
			13) PI_KODI_VERSION='22' ;;
		esac
		if [ -n "$PI_KODI_VERSION" ]; then
			warn "Verziu Kodi som nezistil priamo, odhadujem $PI_KODI_VERSION z LibreELEC $_le."
			warn "Ak to nesedi, zadaj ju rucne: KODI_MAJOR=<cislo> $0 install"
		fi
	fi

	[ -n "$PI_KODI_VERSION" ] || return 1
	PI_KODI_MAJOR="${PI_KODI_VERSION%%.*}"
	return 0
}

kodi_codename() {
	case "$1" in
		18) echo 'Leia' ;;
		19) echo 'Matrix' ;;
		20) echo 'Nexus' ;;
		21) echo 'Omega' ;;
		22) echo 'Piers' ;;
		*)  echo '' ;;
	esac
}

pi_active_skin() {
	pi_ssh_quiet "cat $PI_KODI_HOME/userdata/guisettings.xml 2>/dev/null" \
		| run_py "$PY_READ_SETTING" 'lookandfeel.skin' 2>/dev/null \
		| awk -F'\t' '{print $2}'
}

cmd_info() {
	require_pi

	PI_OS_NAME=$(pi_ssh_quiet 'sed -n "s/^PRETTY_NAME=\"\{0,1\}\([^\"]*\)\"\{0,1\}/\1/p" /etc/os-release' | head -n 1 | tr -d '\r')

	say "Server s Kodi ($PI_HOST)"
	[ -n "$PI_OS_NAME" ] && echo "  System      : $PI_OS_NAME"
	echo "  Model       : $(pi_ssh_quiet 'cat /proc/device-tree/model 2>/dev/null | tr -d "\000"')"
	echo "  Procesor    : $(pi_ssh_quiet 'uname -m' | tr -d '\r')"
	echo "  Prihlaseny  : $PI_USER$([ -n "$PI_SUDO" ] && echo ' (systemctl cez sudo)')"
	echo "  Kodi profil : ${PI_KODI_HOME:-?}"
	if [ -n "$PI_KODI_SERVICE" ]; then
		echo "  Sluzba Kodi : $PI_KODI_SERVICE"
	else
		echo "  Sluzba Kodi : ${C_YEL}ziadna systemd sluzba${C_OFF}"
	fi

	if detect_pi_kodi_version; then
		echo "  Kodi        : $PI_KODI_VERSION $(kodi_codename "$PI_KODI_MAJOR")"
	else
		warn "Verziu Kodi sa nepodarilo zistit. Zadaj ju rucne: KODI_MAJOR=21 $0 install"
	fi

	_skin=$(pi_active_skin)
	[ -n "$_skin" ] && echo "  Skin        : $_skin"

	if pi_kodi_running; then
		echo "  Stav        : ${C_GRN}Kodi bezi${C_OFF}"
	else
		echo "  Stav        : ${C_DIM}Kodi vypnute${C_OFF}"
	fi

	echo
	say "Doplnky na Pi (uzivatelske, mimo systemovych)"
	pi_ssh_quiet "ls -1 $PI_KODI_HOME/addons 2>/dev/null" | tr -d '\r' \
		| grep -v '^packages$' | grep -v '^temp$' | sed 's/^/  /'

	echo
	say "Doplnky s vlastnymi nastaveniami (addon_data)"
	pi_ssh_quiet "ls -1 $PI_KODI_HOME/userdata/addon_data 2>/dev/null" | tr -d '\r' | sed 's/^/  /'
}

# ================================================================ creds =====

# Iba prihlasovacie meno a heslo. Tokeny (kraska.token, ws_token,
# system.auth_token, kra_token, trakt.*) a kontrolne sucty sa zamerne
# nezobrazuju - pouzivatel ich nechcel.
SC_USER_IDS='kraska.user kruser wsuser'
SC_PASS_IDS='kraska.pass krpass wspass'

cmd_creds() {
	require_pi

	_sc_settings="$PI_KODI_HOME/userdata/addon_data/$SC_ADDON_ID/settings.xml"

	if ! pi_ssh_quiet "test -f $(sh_quote "$_sc_settings")"; then
		err "Na Pi nenachadzam $_sc_settings"
		echo
		dim "Doplnky s nastaveniami, ktore tam su:"
		pi_ssh_quiet "ls -1 $PI_KODI_HOME/userdata/addon_data 2>/dev/null" | tr -d '\r' | sed 's/^/  /'
		exit 1
	fi

	# Kodi zapisuje nastavenia az pri ukonceni. Ak bezi, hodnoty na disku
	# mozu byt stare - upozornime.
	if pi_kodi_running; then
		warn "Kodi na Pi prave bezi - settings.xml na disku moze byt starsi."
		warn "Ak by heslo nesedelo, vypni Kodi na Pi (./kodi-switch.sh off) a spusti to znova."
	fi

	_dump="$WORK_DIR/sc.tsv"
	# shellcheck disable=SC2086
	read_settings "$_sc_settings" $SC_USER_IDS $SC_PASS_IDS > "$_dump" || die "Nepodarilo sa precitat nastavenia Stream Cinema."

	# shellcheck disable=SC2086
	_user=$(first_nonempty_setting "$_dump" $SC_USER_IDS || true)
	# shellcheck disable=SC2086
	_pass=$(first_nonempty_setting "$_dump" $SC_PASS_IDS || true)

	echo
	say "Stream Cinema - prihlasovacie udaje z Pi"
	if [ -n "$_user" ]; then
		printf '  Meno   : %s\n' "$_user"
	else
		printf '  Meno   : %s(nevyplnene)%s\n' "$C_YEL" "$C_OFF"
	fi
	if [ -n "$_pass" ]; then
		printf '  Heslo  : %s\n' "$_pass"
	else
		printf '  Heslo  : %s(nevyplnene)%s\n' "$C_YEL" "$C_OFF"
	fi
	echo
	dim "  (tokeny a session kluce sa zamerne nevypisuju)"

	if [ -z "$_user" ] && [ -z "$_pass" ]; then
		echo
		warn "V settings.xml nie su ziadne prihlasovacie polia vyplnene."
		warn "Skontroluj, ci sa Stream Cinema neprihlasuje cez iny doplnok."
	fi
}

# ============================================================== install =====

# Pozor na Rosettu: v x86_64 shelle na Apple Silicone hlasi `uname -m`
# x86_64, takze by sme stiahli Intel build na M-cko.
mac_arch() {
	if [ "$(uname -m)" = 'arm64' ] \
		|| [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = '1' ] \
		|| [ "$(sysctl -n sysctl.proc_translated 2>/dev/null)" = '1' ]; then
		echo 'arm64'
	elif [ "$(uname -m)" = 'x86_64' ]; then
		echo 'x86_64'
	else
		echo ''
	fi
}

mac_kodi_installed_version() {
	[ -d "$MAC_KODI_APP" ] || return 1
	/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' \
		"$MAC_KODI_APP/Contents/Info.plist" 2>/dev/null
}

cmd_install() {
	[ "$(uname -s)" = 'Darwin' ] || die "Tento prikaz sa spusta na macOS."

	_arch=$(mac_arch)
	[ -n "$_arch" ] || die "Neznama architektura: $(uname -m)"

	_want_major="${KODI_MAJOR:-}"
	if [ -z "$_want_major" ]; then
		require_pi
		detect_pi_kodi_version || die "Neviem zistit verziu Kodi na Pi. Zadaj rucne: KODI_MAJOR=21 $0 install"
		_want_major="$PI_KODI_MAJOR"
	fi

	_code=$(kodi_codename "$_want_major")
	[ -n "$_code" ] || die "Neznama verzia Kodi: $_want_major"

	say "Chcem Kodi $_want_major ($_code) pre $_arch"

	if [ -d "$MAC_KODI_APP" ]; then
		_have=$(mac_kodi_installed_version || echo '')
		if [ "${_have%%.*}" = "$_want_major" ]; then
			ok "Kodi $_have uz je nainstalovane - preskakujem instalaciu."
			return 0
		fi
		warn "Nainstalovane je Kodi ${_have:-?}, chcem $_want_major."
		confirm "Prepisat $MAC_KODI_APP?" || die "Zrusene."
		mac_kodi_stop
	fi

	# POZOR: macOS buildy su na /releases/osx/, NIE na /releases/darwin/
	# (tam su iOS/tvOS .deb balicky). Staršie vydania mirror presuva do old/.
	_base="https://mirrors.kodi.tv/releases/osx/$_arch"
	say "Hladam build na $_base ..."

	_cands="$WORK_DIR/cands.txt"
	: > "$_cands"
	for _sub in '' 'old/'; do
		_idx="$WORK_DIR/index-${_sub%/}.html"
		if curl -fsSL --retry 2 "$_base/$_sub" -o "$_idx" 2>/dev/null; then
			tr -c 'A-Za-z0-9._-' '\n' < "$_idx" \
				| grep -oE "kodi-${_want_major}\.[0-9]+(\.[0-9]+)?-${_code}-${_arch}\.dmg" \
				| sed "s|^|$_sub|" >> "$_cands"
		fi
	done

	# najvyssia verzia (radime podla mena suboru bez adresara)
	_file=$(sed 's|.*/||' "$_cands" | sort -V -u | tail -n 1)

	if [ -z "$_file" ]; then
		err "Na $_base/ som nenasiel stabilne DMG pre Kodi $_want_major ($_code)."
		if [ "$_want_major" -ge 22 ] 2>/dev/null; then
			warn "Kodi $_want_major este nema stabilne vydanie (je len beta v /snapshots/)."
			warn "Skus nizsiu verziu:  KODI_MAJOR=21 $0 install"
		fi
		exit 1
	fi

	# najdi, v ktorom adresari subor je
	_path=$(grep -E "(^|/)$(printf '%s' "$_file" | sed 's/\./\\./g')$" "$_cands" | head -n 1)
	[ -n "$_path" ] || _path="$_file"

	say "Stahujem $_path"
	_dmg="$WORK_DIR/$_file"
	curl -fL --retry 3 --retry-delay 2 --progress-bar "$_base/$_path" -o "$_dmg" \
		|| die "Stahovanie zlyhalo."

	say "Pripajam obraz..."
	_mnt="$WORK_DIR/mnt"
	mkdir -p "$_mnt"
	# 'qn' odklikne pripadnu licenciu, aby hdiutil necakal donekonecna
	if ! printf 'qn\n' | hdiutil attach -quiet -nobrowse -readonly -noverify \
			-noautoopen -mountpoint "$_mnt" "$_dmg"; then
		die "hdiutil attach zlyhal."
	fi
	_detach() { hdiutil detach -quiet "$_mnt" 2>/dev/null || hdiutil detach -force "$_mnt" >/dev/null 2>&1 || true; }

	_src=$(find "$_mnt" -maxdepth 1 -name '*.app' -print 2>/dev/null | head -n 1)
	if [ -z "$_src" ]; then
		_detach
		die "V DMG nie je .app."
	fi

	say "Kopirujem do $(dirname "$MAC_KODI_APP") ..."
	# ditto --noqtn: kopia vobec nedostane priznak karanteny,
	# takze ju Gatekeeper nezablokuje pri prvom spusteni.
	_sudo=''
	if [ ! -w "$(dirname "$MAC_KODI_APP")" ]; then
		warn "Do $(dirname "$MAC_KODI_APP") nemam pravo zapisu - pouzijem sudo."
		_sudo='sudo'
	fi
	$_sudo rm -rf "$MAC_KODI_APP"
	if ! $_sudo ditto --noqtn "$_src" "$MAC_KODI_APP"; then
		_detach
		die "Kopirovanie zlyhalo."
	fi
	_detach

	# istota, keby ditto priznak predsa preniesol
	$_sudo xattr -r -d com.apple.quarantine "$MAC_KODI_APP" 2>/dev/null || true

	ok "Nainstalovane: Kodi $(mac_kodi_installed_version || echo "$_want_major")"
}

# ================================================================= sync =====

# Doplnky, ktore sa NEPRENASAJU: su skompilovane pre ARM Linux alebo su
# specificke pre LibreELEC. macOS build Kodi si vlastne verzie prinasa sam.
SKIP_ADDON_PATTERNS='
^packages$
^temp$
^os\.
^virtual\.
^driver\.
^peripheral\.
^inputstream\.
^imagedecoder\.
^audiodecoder\.
^audioencoder\.
^visualization\.
^screensaver\.
^pvr\.
^game\.
^vfs\.
^service\.libreelec\.
^repository\.libreelec\.
^service\.system\.
'

# Roztriedi doplnky na Pi na "take" / "skip". Bezi NA PI, lebo cita jeho
# adresar s doplnkami. Rovnaku logiku ako Kodi: <platform> v addon.xml
# rozhoduje, ci doplnok na danej platforme vobec nabehne. Kodi doplnok s
# nesediacou platformou ticho zahodi - nikde sa neukaze a nic nenapise.
PY_CLASSIFY_ADDONS='
import os, re, sys
import xml.etree.ElementTree as ET

root_dir, arch, skip_re = sys.argv[1], sys.argv[2], sys.argv[3]
skip_rx = re.compile(skip_re) if skip_re else None

# tokeny, ktore macOS build Kodi akceptuje (podla PlatformSupportsAddon)
OK = {"all", "osx"}
if arch == "arm64":
    OK |= {"osxarm64", "osx-arm64"}
else:
    OK |= {"osx64", "osx-x86_64"}

BIN_EXT = (".so", ".dylib", ".dll", ".pyd")

def has_binary(path):
    for base, dirs, files in os.walk(path):
        if base[len(path):].count(os.sep) > 3:
            dirs[:] = []
            continue
        for f in files:
            low = f.lower()
            if low.endswith(BIN_EXT) or ".so." in low:
                return True
    return False

def platforms(addon_xml):
    try:
        tree = ET.parse(addon_xml)
    except Exception:
        return None
    for el in tree.getroot().iter("platform"):
        text = (el.text or "").strip()
        if not text:
            return []
        return [t for t in re.split(r"[\s,]+", text.lower()) if t]
    return []

try:
    names = sorted(os.listdir(root_dir))
except Exception as e:
    sys.stderr.write("adresar s doplnkami sa neda precitat: %s\n" % e)
    sys.exit(2)

for name in names:
    path = os.path.join(root_dir, name)
    if not os.path.isdir(path):
        continue
    if skip_rx and skip_rx.search(name):
        print("%s\tskip\tsystemovy alebo binarny typ" % name)
        continue
    axml = os.path.join(path, "addon.xml")
    if not os.path.isfile(axml):
        print("%s\tskip\tbez addon.xml" % name)
        continue
    plats = platforms(axml)
    if plats is None:
        print("%s\tskip\tchybne addon.xml" % name)
        continue
    if plats and not (set(plats) & OK):
        print("%s\tskip\tplatforma %s" % (name, "/".join(plats)))
        continue
    if has_binary(path):
        print("%s\tskip\tobsahuje skompilovane subory" % name)
        continue
    print("%s\ttake\t" % name)
'

# Subory z userdata, ktore su prenositelne 1:1.
PORTABLE_USERDATA='
sources.xml
mediasources.xml
favourites.xml
RssFeeds.xml
profiles.xml
advancedsettings.xml
'

cmd_sync() {
	[ "$(uname -s)" = 'Darwin' ] || die "Tento prikaz sa spusta na macOS."
	require_pi

	[ -d "$MAC_KODI_APP" ] || die "Najprv nainstaluj Kodi: $0 install"

	# Kodi musi byt vypnute na oboch stranach:
	# - na Pi aby doflushlo settings.xml na disk
	# - na Macu aby sme mu nepisali pod rukami do profilu
	mac_kodi_stop
	_pi_was_running=0
	if pi_kodi_running; then
		_pi_was_running=1
		pi_kodi_stop
	fi

	if [ ! -d "$MAC_KODI_HOME" ]; then
		warn "Profil Kodi na Macu este neexistuje."
		say "Spustam Kodi raz, aby si ho vytvorilo (zavri ho, ked nabehne)..."
		open -a "$MAC_KODI_APP"
		_n=0
		while [ ! -d "$MAC_KODI_HOME/userdata" ]; do
			_n=$((_n + 1))
			[ "$_n" -gt 60 ] && die "Profil sa nevytvoril. Spusti Kodi rucne, zavri ho a skus znova."
			sleep 1
		done
		sleep 3
		mac_kodi_stop
	fi

	# Zaloha
	_stamp=$(date +%Y%m%d-%H%M%S)
	_backup="${MAC_KODI_HOME}.zaloha-$_stamp"
	say "Zalohujem doterajsi profil do:"
	dim "  $_backup"
	cp -R "$MAC_KODI_HOME" "$_backup" || die "Zaloha zlyhala."
	ok "Zaloha hotova."

	mkdir -p "$MAC_KODI_HOME/userdata/addon_data" "$MAC_KODI_HOME/addons"

	# ---------------------------------------------------------- doplnky ----
	say "Zistujem, ktore doplnky sa daju preniest..."

	_class="$WORK_DIR/addons-class.tsv"
	_skip_re=$(printf '%s' "$SKIP_ADDON_PATTERNS" | grep -v '^$' | paste -sd'|' -)

	if pi_has_python3; then
		pi_run_py "$PY_CLASSIFY_ADDONS" "$PI_KODI_HOME/addons" "$(mac_arch)" "$_skip_re" \
			< /dev/null > "$_class" || die "Nepodarilo sa pozriet doplnky na Pi."
	else
		warn "Na Pi nie je python3 - triedim doplnky len podla nazvu a pritomnosti .so"
		pi_ssh_quiet "cd $(sh_quote "$PI_KODI_HOME/addons") && for d in */; do
			n=\${d%/}
			if find \"\$d\" -maxdepth 3 \\( -name '*.so' -o -name '*.so.*' -o -name '*.dylib' \\) 2>/dev/null | head -n 1 | grep -q .; then
				printf '%s\tskip\tobsahuje skompilovane subory\n' \"\$n\"
			else
				printf '%s\ttake\t\n' \"\$n\"
			fi
		done" | tr -d '\r' | awk -F'\t' -v re="$_skip_re" \
			'$1 ~ re {printf "%s\tskip\tsystemovy alebo binarny typ\n", $1; next} {print}' > "$_class"
	fi

	_take="$WORK_DIR/addons-take.txt"
	awk -F'\t' '$2=="take" {print $1}' "$_class" > "$_take"

	awk -F'\t' '$2=="skip" {printf "  preskakujem (%s): %s\n", $3, $1}' "$_class" \
		| while IFS= read -r _l; do dim "$_l"; done

	_count=$(wc -l < "$_take" | tr -d ' ')
	say "Prenasam $_count doplnkov..."

	while IFS= read -r _a; do
		[ -n "$_a" ] || continue
		printf '  %s\n' "$_a"
		rm -rf "$MAC_KODI_HOME/addons/$_a"
		pi_scp -r "$PI_USER@$PI_HOST:$PI_KODI_HOME/addons/$_a" "$MAC_KODI_HOME/addons/" \
			|| warn "  nepodarilo sa preniest $_a"
	done < "$_take"

	# ------------------------------------------------------- addon_data ----
	say "Prenasam nastavenia doplnkov (addon_data) vratane prihlasenia..."
	pi_scp -r "$PI_USER@$PI_HOST:$PI_KODI_HOME/userdata/addon_data/." \
		"$MAC_KODI_HOME/userdata/addon_data/" \
		|| warn "addon_data sa nepodarilo preniest cele."

	if pi_ssh_quiet "test -d $PI_KODI_HOME/userdata/profiles"; then
		warn "Na Pi su viacere Kodi profily (userdata/profiles/)."
		warn "Prenasam len hlavny profil - ostatne si prenes rucne."
	fi

	scrub_sc_session

	# --------------------------------------------------- ostatne subory ----
	say "Prenasam zdroje, oblubene a databazu kniznice..."
	for _f in $PORTABLE_USERDATA; do
		if pi_ssh_quiet "test -f $PI_KODI_HOME/userdata/$_f"; then
			pi_scp "$PI_USER@$PI_HOST:$PI_KODI_HOME/userdata/$_f" \
				"$MAC_KODI_HOME/userdata/$_f" && printf '  %s\n' "$_f"
		fi
	done

	if pi_ssh_quiet "test -d $PI_KODI_HOME/userdata/keymaps"; then
		pi_scp -r "$PI_USER@$PI_HOST:$PI_KODI_HOME/userdata/keymaps" \
			"$MAC_KODI_HOME/userdata/" && printf '  keymaps/\n'
	fi

	# SQLite subory su bajtovo prenositelne medzi ARM Linuxom a macOS a pri
	# rovnakej verzii Kodi sedia aj nazvy, takze nebezi ziadna migracia.
	# MyVideos = kniznica + co uz mas pozrete, ViewModes = nastavenie zobrazenia,
	# Textures + Thumbnails = cache obrazkov.
	# Addons*.db sa NEKOPIRUJE: Kodi pri starte vyhodi z nej vsetky doplnky,
	# ktore na Macu nie su, vratane repozitarov, a naopak vie nechat vypnute
	# tie, ktore mali na Pi enabled=0.
	# TV*/Epg*.db patria PVR doplnkom, ktore na Macu nebudu.
	mkdir -p "$MAC_KODI_HOME/userdata/Database"
	for _db in $(pi_ssh_quiet "ls -1 $PI_KODI_HOME/userdata/Database 2>/dev/null" \
			| tr -d '\r' | grep -E '^(My(Videos|Music)|ViewModes|Textures)[0-9]+\.db$'); do
		pi_scp "$PI_USER@$PI_HOST:$PI_KODI_HOME/userdata/Database/$_db" \
			"$MAC_KODI_HOME/userdata/Database/$_db" && printf '  Database/%s\n' "$_db"
	done

	if [ -z "${SKIP_THUMBNAILS:-}" ] && pi_ssh_quiet "test -d $PI_KODI_HOME/userdata/Thumbnails"; then
		_tsize=$(pi_ssh_quiet "du -sh $PI_KODI_HOME/userdata/Thumbnails 2>/dev/null | cut -f1" | tr -d '\r')
		say "Prenasam cache obrazkov (Thumbnails${_tsize:+, $_tsize})..."
		dim "  (preskocis cez SKIP_THUMBNAILS=1)"
		pi_scp -r "$PI_USER@$PI_HOST:$PI_KODI_HOME/userdata/Thumbnails" \
			"$MAC_KODI_HOME/userdata/" || warn "Thumbnails sa nepodarilo preniest cele."
	fi

	audit_local_paths

	# ------------------------------------------ registracia a zapnutie -----
	# Kodi rozhoduje o zapnuti doplnku podla Addons*.db, NIE podla toho, ci
	# je priecinok na disku. Skopirovany doplnok sa pri starte zaregistruje,
	# ale s enabled=0 - cize by tam vsetko lezalo vypnute. Preto Kodi raz
	# spustime (nech si doplnky zapise do DB), vypneme a v DB ich zapneme.
	say "Spustam Kodi, aby si nove doplnky zaregistrovalo..."
	open -a "$MAC_KODI_APP"
	sleep 25
	mac_kodi_stop

	enable_copied_addons "$_take"

	# ------------------------------------------------------ guisettings ----
	# Az teraz, ked je skin zapnuty. Keby sme lookandfeel.skin zapisali skor,
	# Kodi by skin nenacitalo (bol by vypnuty), spadlo by spat na Estuary a
	# nastavenie by si prepisalo.
	sync_guisettings

	# Uplne nakoniec, az ked uz Kodi na Macu viac nepobezi: over, ze
	# system.uuid naozaj sedi s Pi, a zalohuj ho mimo profilu.
	echo
	say "Overujem identitu zariadenia voci Stream Cinema..."
	if ! sc_uuid_enforce; then
		warn "system.uuid sa nepodarilo zrovnat - sprav to este raz cez:  $0 uuid"
	fi

	echo
	ok "Profil prenesenny. Zaloha povodneho: $_backup"

	echo
	warn "Kodi nechavam vypnute na oboch stranach - nesmu bezat naraz."
	dim "  Zapnut Mac:  ./kodi-switch.sh mac"
	dim "  Zapnut Pi :  ./kodi-switch.sh pi"
}

# V Kodi rozhoduje o zapnuti doplnku tabulka `installed` v Addons*.db.
enable_copied_addons() {
	_list="$1"

	if ! command -v sqlite3 >/dev/null 2>&1; then
		warn "Na Macu nie je sqlite3 - doplnky budes musiet zapnut rucne."
		warn "V Kodi: Doplnky -> Moje doplnky -> kazdy zapni."
		return 0
	fi

	_adb=$(ls -1 "$MAC_KODI_HOME/userdata/Database/"Addons*.db 2>/dev/null | sort -V | tail -n 1)
	if [ -z "$_adb" ]; then
		warn "Nenasiel som Addons*.db - doplnky zapni rucne v Kodi."
		return 0
	fi

	say "Zapinam prenesene doplnky v $(basename "$_adb") ..."

	# zoznam id-ciek pre SQL, s escapovanym apostrofom
	_in=$(sed "s/'/''/g; s/^/'/; s/\$/'/" "$_list" | grep -v "^''$" | paste -sd',' -)
	if [ -z "$_in" ]; then
		warn "Ziadne doplnky na zapnutie."
		return 0
	fi

	if ! sqlite3 "$_adb" "UPDATE installed SET enabled=1 WHERE addonID IN ($_in);"; then
		warn "Zapis do Addons DB zlyhal - doplnky zapni rucne v Kodi."
		return 0
	fi

	# novsie schemy maju aj dovod vypnutia; ak stlpec nie je, prikaz ticho zlyha
	sqlite3 "$_adb" "UPDATE installed SET disabledReason=0 WHERE addonID IN ($_in);" 2>/dev/null || true

	_want=$(grep -c . "$_list" 2>/dev/null || echo 0)
	_on=$(sqlite3 "$_adb" "SELECT count(*) FROM installed WHERE enabled=1 AND addonID IN ($_in);" 2>/dev/null || echo '?')
	_known=$(sqlite3 "$_adb" "SELECT count(*) FROM installed WHERE addonID IN ($_in);" 2>/dev/null || echo '?')

	ok "Zapnute: $_on z $_want prenesenych doplnkov."

	if [ "$_known" != '?' ] && [ "$_known" -lt "$_want" ] 2>/dev/null; then
		warn "Kodi si $((_want - _known)) doplnkov vobec nezaregistrovalo."
		warn "Zvycajne im chyba zavislost alebo nesedi verzia Kodi."
		dim "  Pozri ~/Library/Logs/kodi.log"
	fi
	if [ "$_on" = '0' ]; then
		warn "Nezapol sa ziadny - zapni ich rucne: Doplnky -> Moje doplnky."
	fi
}

# Nastavi <setting> na dane hodnoty. Argumenty su dvojice: id hodnota id hodnota...
# XML cita zo stdin, vysledok pise na stdout. Chybajuci uzol vytvori.
PY_SET_SETTINGS='
import sys, xml.etree.ElementTree as ET
args = sys.argv[1:]
if len(args) % 2:
    sys.stderr.write("ocakavam dvojice id hodnota\n")
    sys.exit(2)
pairs = list(zip(args[0::2], args[1::2]))
data = sys.stdin.buffer.read()
if data.strip():
    root = ET.fromstring(data)
else:
    root = ET.Element("settings", {"version": "2"})
# Kodi 18+ drzi hodnotu v texte, starsie v atribute value
uses_attr = any(el.get("value") is not None for el in root.iter("setting"))
by_id = {}
for el in root.iter("setting"):
    sid = el.get("id")
    if sid:
        by_id[sid] = el
for sid, val in pairs:
    el = by_id.get(sid)
    if el is None:
        el = ET.SubElement(root, "setting", {"id": sid})
        by_id[sid] = el
    # default="true" by Kodi hodnotu precitalo a hned zahodilo
    if "default" in el.attrib:
        del el.attrib["default"]
    if uses_attr:
        el.set("value", val)
        el.text = None
    else:
        el.text = val
sys.stdout.buffer.write(ET.tostring(root, encoding="utf-8", xml_declaration=True))
'

# Odstrani <setting> s danymi id. XML cita zo stdin, vysledok pise na stdout.
PY_STRIP_SETTINGS='
import sys, xml.etree.ElementTree as ET
targets = set(sys.argv[1:])
data = sys.stdin.buffer.read()
if not data.strip():
    sys.exit(3)
root = ET.fromstring(data)
removed = []
for parent in root.iter():
    for child in list(parent):
        if child.tag == "setting" and child.get("id") in targets:
            parent.remove(child)
            removed.append(child.get("id"))
sys.stderr.write("%s\n" % " ".join(sorted(set(removed))))
sys.stdout.buffer.write(ET.tostring(root, encoding="utf-8", xml_declaration=True))
'

# Session kra.sk sa NEPRENASA - vzdy. Doplnok si po prihlaseni menom a heslom
# vyrobi novu; `kraska.chsum` je len lokalna kontrolna suma nad udajmi a zvonka
# sa aj tak neda spravne vypocitat.
SC_KRASKA_SESSION_IDS='kraska.token kraska.chsum kra_token kra_chsum ws_token'

# Identita zariadenia voci stream-cinema.online sa PRENASA VZDY a nikdy sa
# nemaze. Doplnok posiela `system.uuid` v hlavicke X-Uuid aj v query ako uid=
# a `system.auth_token` v X-AUTH-TOKEN. Tie dve patria k sebe: token si server
# vydava vymenou za konkretne uuid. Nove uuid so zdedenym tokenom = nesuladna
# dvojica a modalne okno "Vas AUTH-TOKEN je neplatny".
# Kedze Pi a Mac nikdy nebezia naraz, navonok to ma byt JEDNO zariadenie,
# ktore sa presuva medzi strojmi - s uuid, ake je prave na Pi.
# Tieto sa teda pri prenose NIKDY nemazu:
SC_IDENTITY_IDS='system.uuid system.auth_token system.auth_tokens'

# Vypise, ci sa polia identity na Macu zhoduju s Pi.
sc_identity_compare() {
	_pf=$(pi_sc_settings_path)
	_mf=$(mac_sc_settings_path)
	[ -f "$_mf" ] || return 0

	# shellcheck disable=SC2086
	read_settings "$_pf" $SC_IDENTITY_IDS > "$WORK_DIR/id-pi.tsv" 2>/dev/null || return 0
	# shellcheck disable=SC2086
	run_py "$PY_READ_SETTING" $SC_IDENTITY_IDS < "$_mf" > "$WORK_DIR/id-mac.tsv" 2>/dev/null || return 0

	for _id in $SC_IDENTITY_IDS; do
		_a=$(awk -F'\t' -v k="$_id" '$1==k {print $2}' "$WORK_DIR/id-pi.tsv")
		_b=$(awk -F'\t' -v k="$_id" '$1==k {print $2}' "$WORK_DIR/id-mac.tsv")
		if [ -z "$_a" ] && [ -z "$_b" ]; then
			printf '  %-22s %s\n' "$_id" "${C_DIM}(nikde nevyplnene)${C_OFF}"
		elif [ "$_a" = "$_b" ]; then
			printf '  %-22s %ssedi%s\n' "$_id" "$C_GRN" "$C_OFF"
		else
			printf '  %-22s %sLISI SA%s  Pi=%s Mac=%s\n' "$_id" "$C_YEL" "$C_OFF" \
				"${_a:-(prazdne)}" "${_b:-(prazdne)}"
		fi
	done
}

scrub_sc_session() {
	_scf="$MAC_KODI_HOME/userdata/addon_data/$SC_ADDON_ID/settings.xml"
	[ -f "$_scf" ] || return 0

	say "Cistim session kra.sk (identita zariadenia sa prenasa nedotknuta)..."

	_tmp="$WORK_DIR/sc-clean.xml"
	# shellcheck disable=SC2086
	if run_py "$PY_STRIP_SETTINGS" $SC_KRASKA_SESSION_IDS < "$_scf" > "$_tmp" 2>"$WORK_DIR/sc-removed.txt"; then
		if [ -s "$_tmp" ]; then
			cp "$_tmp" "$_scf"
			_rm=$(tr -d '\n' < "$WORK_DIR/sc-removed.txt")
			[ -n "$_rm" ] && dim "  odstranene: $_rm"
			ok "Do kra.sk sa doplnok prihlasi nanovo menom a heslom."
		fi
	else
		warn "Cistenie zlyhalo - Stream Cinema sa do kra.sk aj tak prihlasi nanovo."
		warn "Ak by robil problemy, zmaz v jeho nastaveniach kraska.token a kraska.chsum."
	fi
}

# ------------------------------------------------------------ uuid ---------
#
# Zaloha je ZAMERNE mimo Kodi profilu. Profil sa pri kazdom 'sync' prepisuje
# a da sa zmazat aj preinstalaciou Kodi - uuid by sa tym stratilo navzdy,
# lebo doplnok si vtedy vyrobi nove a stare uz nikde nie je.

SC_UUID_DIR="${SC_UUID_DIR:-$HOME/Library/Application Support/kodi-mac-clone}"
SC_UUID_FILE="$SC_UUID_DIR/stream-cinema-uuid.txt"
SC_UUID_HISTORY="$SC_UUID_DIR/stream-cinema-uuid.history"

sc_uuid_backup() {
	# sc_uuid_backup <uuid> <odkial>
	_u="$1"; _src="${2:-?}"
	[ -n "$_u" ] || return 1

	mkdir -p "$SC_UUID_DIR" || return 1

	_prev=''
	[ -f "$SC_UUID_FILE" ] && _prev=$(tr -d '\r\n' < "$SC_UUID_FILE")

	printf '%s\n' "$_u" > "$SC_UUID_FILE"
	chmod 600 "$SC_UUID_FILE" 2>/dev/null || true

	if [ "$_prev" != "$_u" ]; then
		printf '%s\t%s\t%s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$_u" "$_src" >> "$SC_UUID_HISTORY"
		chmod 600 "$SC_UUID_HISTORY" 2>/dev/null || true
		if [ -n "$_prev" ]; then
			warn "uuid sa ZMENILO oproti zalohe:"
			dim  "    predtym: $_prev"
			dim  "    teraz  : $_u"
			dim  "  historia: $SC_UUID_HISTORY"
		else
			ok "uuid zazalohovane: $SC_UUID_FILE"
		fi
	fi
	return 0
}

sc_uuid_backed_up() {
	[ -f "$SC_UUID_FILE" ] || return 1
	tr -d '\r\n' < "$SC_UUID_FILE"
}

pi_sc_settings_path() {
	printf '%s' "$PI_KODI_HOME/userdata/addon_data/$SC_ADDON_ID/settings.xml"
}

mac_sc_settings_path() {
	printf '%s' "$MAC_KODI_HOME/userdata/addon_data/$SC_ADDON_ID/settings.xml"
}

sc_uuid_pi() {
	read_settings "$(pi_sc_settings_path)" 'system.uuid' 2>/dev/null \
		| awk -F'\t' '$1=="system.uuid" {print $2}'
}

sc_uuid_mac() {
	_f=$(mac_sc_settings_path)
	[ -f "$_f" ] || return 0
	run_py "$PY_READ_SETTING" 'system.uuid' < "$_f" 2>/dev/null \
		| awk -F'\t' '$1=="system.uuid" {print $2}'
}

# Zapise na Mac uuid (a k nemu patriaci token) presne tak, ako je na Pi.
sc_uuid_enforce() {
	_f=$(mac_sc_settings_path)

	_pi=$(sc_uuid_pi)
	if [ -z "$_pi" ]; then
		warn "Na Pi nie je vyplnene system.uuid - nemam co prenasat."
		warn "Spusti raz Stream Cinema na Pi, aby si ho vyrobilo, a zopakuj to."
		_bk=$(sc_uuid_backed_up || true)
		if [ -n "$_bk" ]; then
			dim "  (v zalohe mam $_bk - zapisat sa da cez: $0 uuid restore)"
		fi
		return 1
	fi

	# Zalohuj hned, este pred akymkolvek zapisom.
	sc_uuid_backup "$_pi" "Pi:$PI_HOST" || warn "Zalohu uuid sa nepodarilo ulozit."

	if [ ! -f "$_f" ]; then
		warn "Na Macu este nie su nastavenia Stream Cinema - najprv spusti 'sync'."
		return 1
	fi

	_mac=$(sc_uuid_mac)
	if [ "$_mac" = "$_pi" ]; then
		ok "system.uuid na Macu sedi s Pi: $_pi"
		return 0
	fi

	if [ -n "$_mac" ]; then
		warn "system.uuid na Macu je INY ako na Pi:"
		dim  "    Pi  : $_pi"
		dim  "    Mac : $_mac"
	else
		warn "system.uuid na Macu chyba."
	fi

	if mac_kodi_running; then
		warn "Kodi na Macu bezi - zapis by prepisalo pri ukonceni."
		mac_kodi_stop
	fi

	say "Zapisujem na Mac uuid z Pi..."
	_tmp="$WORK_DIR/sc-uuid.xml"
	if ! run_py "$PY_SET_SETTINGS" 'system.uuid' "$_pi" < "$_f" > "$_tmp" || [ ! -s "$_tmp" ]; then
		err "Zapis system.uuid zlyhal."
		return 1
	fi
	cp "$_tmp" "$_f"

	_check=$(sc_uuid_mac)
	if [ "$_check" = "$_pi" ]; then
		ok "system.uuid na Macu je teraz: $_pi"
		return 0
	fi
	err "Overenie zlyhalo - na Macu je stale '$_check'."
	return 1
}

# Zapise na Mac konkretne uuid (pouziva sa pri 'restore').
sc_uuid_write() {
	_u="$1"
	_f=$(mac_sc_settings_path)
	[ -f "$_f" ] || die "Na Macu este nie su nastavenia Stream Cinema - spusti 'sync'."
	mac_kodi_running && mac_kodi_stop
	_tmp="$WORK_DIR/sc-uuid.xml"
	run_py "$PY_SET_SETTINGS" 'system.uuid' "$_u" < "$_f" > "$_tmp" && [ -s "$_tmp" ] \
		|| die "Zapis system.uuid zlyhal."
	cp "$_tmp" "$_f"
	[ "$(sc_uuid_mac)" = "$_u" ] || die "Overenie zlyhalo."
	ok "system.uuid na Macu je teraz: $_u"
}

cmd_uuid_show() {
	_pi=''
	if resolve_pi_host >/dev/null 2>&1; then
		_pi=$(sc_uuid_pi)
	fi
	_mac=$(sc_uuid_mac || true)
	_bk=$(sc_uuid_backed_up || true)

	say "system.uuid pre Stream Cinema"
	printf '  Pi     : %s\n' "${_pi:-${C_YEL}nedostupne alebo nevyplnene${C_OFF}}"
	printf '  Mac    : %s\n' "${_mac:-${C_YEL}nevyplnene${C_OFF}}"
	printf '  Zaloha : %s\n' "${_bk:-${C_YEL}ziadna${C_OFF}}"
	dim "           $SC_UUID_FILE"

	if [ -n "$_pi" ]; then
		echo
		say "Polia identity voci Stream Cinema"
		sc_identity_compare
	fi

	if [ -n "$_pi" ] && [ -n "$_mac" ] && [ "$_pi" != "$_mac" ]; then
		echo
		warn "Pi a Mac maju INE uuid. Zrovnaj to:  $0 uuid"
	fi
	if [ -f "$SC_UUID_HISTORY" ]; then
		echo
		dim "Historia zmien:"
		sed 's/^/  /' "$SC_UUID_HISTORY" | tail -n 10
	fi
}

cmd_uuid_restore() {
	_bk=$(sc_uuid_backed_up || true)
	[ -n "$_bk" ] || die "Ziadna zaloha uuid ($SC_UUID_FILE)."
	say "Zapisujem na Mac uuid zo zalohy..."
	sc_uuid_write "$_bk"
}

cmd_uuid() {
	case "${1:-}" in
		show)    cmd_uuid_show ;;
		restore) cmd_uuid_restore ;;
		'')      require_pi; sc_uuid_enforce ;;
		*)       die "Pouzitie: $0 uuid [show|restore]" ;;
	esac
}

# Nastavenia, ktore ukazuju na cesty z Raspberry, na Macu neexistuju.
audit_local_paths() {
	_hits=''
	for _f in sources.xml mediasources.xml favourites.xml advancedsettings.xml; do
		_p="$MAC_KODI_HOME/userdata/$_f"
		[ -f "$_p" ] || continue
		if grep -qE '(/storage/|/var/media/|/flash/)' "$_p" 2>/dev/null; then
			_hits="$_hits $_f"
		fi
	done
	if [ -n "$_hits" ]; then
		echo
		warn "Tieto subory ukazuju na cesty z Raspberry, ktore na Macu neexistuju:"
		for _f in $_hits; do
			dim "    userdata/$_f"
			grep -oE '(/storage|/var/media|/flash)[^"<[:space:]]*' "$MAC_KODI_HOME/userdata/$_f" \
				2>/dev/null | sort -u | head -n 5 | sed 's/^/      /'
		done
		warn "Sietove zdroje (smb://, nfs://, http://) su v poriadku, lokalne cesty oprav v Kodi."
	fi
}

# guisettings.xml sa neprenasa cely - par nastaveni je viazanych na hardver
# Raspberry a na Macu by skodili. Vsetko ostatne sa prenasa, aby Kodi na Macu
# vyzeralo a spravalo sa rovnako.
PY_MERGE_GUI='
import sys, xml.etree.ElementTree as ET

# Berieme VSETKO okrem tohoto zoznamu - takto sa prenesie skin, jazyk,
# titulky, kniznica, sporic aj cely vzhlad, cize Mac vyzera naozaj rovnako.
#
# Nechavame Macu jeho vlastne:
#   audiooutput.*   zvukova karta; retazec typu "ALSA:hdmi:CARD=vc4hdmi0" sa
#                   na macOS nezahodi ani neopravi - Kodi len pri kazdom
#                   starte spadne na nahodne zariadenie a v subore ostane
#                   navzdy zla hodnota
#   videoscreen.*   rozlisenie, obrazovka, refresh
#   window.*        velkost okna
#   services.*      nazov zariadenia, porty, heslo k web serveru
#   powermanagement.*  vypinanie/uspavanie
#   videoplayer.use*   HW dekodovanie (vdpau/vaapi/prime/mediacodec) - existuje
#                   len na Linuxe/Androide, macOS ma vlastne usevtb
DENY_PREFIXES = (
    "audiooutput.",
    "videoscreen.",
    "window.",
    "services.",
    "powermanagement.",
)
DENY_EXACT = (
    "debug.screenshotpath",
    "input.libinputkeyboardlayout",
    "videoplayer.prefervaapirender",
)

def wanted(sid):
    if sid in DENY_EXACT:
        return False
    if any(sid.startswith(p) for p in DENY_PREFIXES):
        return False
    if sid.startswith("videoplayer.use"):
        return False
    return True

def value_of(el):
    v = el.get("value")
    return el.text if v is None else v

def set_value(el, val, use_attr):
    if use_attr:
        el.set("value", val if val is not None else "")
        el.text = None
    else:
        el.text = val

pi_path = sys.argv[1]
pi_root = ET.parse(pi_path).getroot()
mac_root = ET.fromstring(sys.stdin.buffer.read())

# zisti, ktory zapis pouziva Mac subor (Kodi 19+ pouziva text, starsie atribut)
uses_attr = False
for el in mac_root.iter("setting"):
    if el.get("value") is not None:
        uses_attr = True
        break

by_id = {}
for el in mac_root.iter("setting"):
    sid = el.get("id")
    if sid:
        by_id[sid] = el

# rodic pre nove polozky
parent = mac_root
changed = 0
for el in pi_root.iter("setting"):
    sid = el.get("id")
    if not sid or not wanted(sid):
        continue
    val = value_of(el)
    if val is None:
        continue
    target = by_id.get(sid)
    if target is None:
        target = ET.SubElement(parent, "setting", {"id": sid})
        by_id[sid] = target
    if value_of(target) != val:
        changed += 1
    set_value(target, val, uses_attr)
    # Kodi berie hodnotu s default="true" ako "nezmenene" a vie ju prepisat
    # svojim vlastnym defaultom. Ked hodnotu nastavujeme, atribut zahodime.
    if "default" in target.attrib:
        del target.attrib["default"]
    for k, v in el.attrib.items():
        if k not in ("id", "value", "default"):
            target.set(k, v)

sys.stderr.write("prenesenych nastaveni vzhladu: %d\n" % changed)
sys.stdout.buffer.write(ET.tostring(mac_root, encoding="utf-8", xml_declaration=True))
'

sync_guisettings() {
	say "Prenasam vzhlad (skin, jazyk, titulky)..."

	_mac_gui="$MAC_KODI_HOME/userdata/guisettings.xml"
	if [ ! -f "$_mac_gui" ]; then
		warn "Na Macu nie je guisettings.xml - skin sa nastavi rucne."
		return 0
	fi
	if ! pi_ssh_quiet "test -f $PI_KODI_HOME/userdata/guisettings.xml"; then
		warn "Na Pi nie je guisettings.xml - preskakujem."
		return 0
	fi

	detect_python
	_out="$WORK_DIR/guisettings.merged.xml"

	if [ "$PY_MODE" = 'remote' ]; then
		_cmd="python3 -c $(sh_quote "$PY_MERGE_GUI") $(sh_quote "$PI_KODI_HOME/userdata/guisettings.xml")"
		if ! pi_ssh_stdin "$_cmd" < "$_mac_gui" > "$_out"; then
			warn "Zlucenie guisettings.xml zlyhalo - vzhlad nastav rucne."
			return 0
		fi
	else
		_pi_gui="$WORK_DIR/guisettings.pi.xml"
		pi_ssh_quiet "cat $PI_KODI_HOME/userdata/guisettings.xml" > "$_pi_gui" || {
			warn "guisettings.xml sa neda stiahnut."; return 0; }
		if ! python3 -c "$PY_MERGE_GUI" "$_pi_gui" < "$_mac_gui" > "$_out"; then
			warn "Zlucenie guisettings.xml zlyhalo - vzhlad nastav rucne."
			return 0
		fi
	fi

	if [ -s "$_out" ]; then
		cp "$_out" "$_mac_gui"
		ok "Vzhlad prenesenny."
	else
		warn "Vysledok zlucenia je prazdny - nechavam povodny guisettings.xml."
	fi
}

# ================================================================ guard =====

GUARD_LABEL='lol.42po.kodi-guard'
GUARD_PLIST="$HOME/Library/LaunchAgents/$GUARD_LABEL.plist"
GUARD_LOG="$HOME/Library/Logs/kodi-guard.log"

cmd_install_guard() {
	[ "$(uname -s)" = 'Darwin' ] || die "Tento prikaz sa spusta na macOS."
	require_pi

	[ -x "$SCRIPT_DIR/kodi-guard.sh" ] || chmod +x "$SCRIPT_DIR/kodi-guard.sh"

	if [ -z "$PI_KODI_SERVICE" ]; then
		warn "Na serveri som nenasiel systemd sluzbu pre Kodi."
		warn "Strazca ho bude musiet ukoncovat cez pkill, co je menej spolahlive"
		warn "(ak ho nieco restartuje, vrati sa)."
		confirm "Pokracovat aj tak?" || die "Zrusene. Nazov sluzby zadas cez PI_KODI_SERVICE."
	fi
	if [ -n "$PI_SUDO" ]; then
		if ! pi_ssh_quiet 'sudo -n true' >/dev/null 2>&1; then
			warn "sudo na serveri pyta heslo - strazca bezi na pozadi a heslo zadat nevie."
			warn "Nastav bezheslove sudo pre systemctl:"
			dim  "    echo '$PI_USER ALL=(ALL) NOPASSWD: /bin/systemctl' | sudo tee /etc/sudoers.d/kodi-switch"
			confirm "Nainstalovat strazcu aj tak?" || die "Zrusene."
		fi
	fi

	mkdir -p "$HOME/Library/LaunchAgents" "$(dirname "$GUARD_LOG")"

	say "Instalujem strazcu vylucnosti..."
	cat > "$GUARD_PLIST" <<-PLIST
	<?xml version="1.0" encoding="UTF-8"?>
	<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
	<plist version="1.0">
	<dict>
	    <key>Label</key>
	    <string>$GUARD_LABEL</string>
	    <key>ProgramArguments</key>
	    <array>
	        <string>/bin/bash</string>
	        <string>$SCRIPT_DIR/kodi-guard.sh</string>
	        <string>run</string>
	    </array>
	    <key>EnvironmentVariables</key>
	    <dict>
	        <key>PI_HOST</key>
	        <string>$PI_HOST</string>
	        <key>PI_USER</key>
	        <string>$PI_USER</string>
	        <key>PI_PORT</key>
	        <string>$PI_PORT</string>
	        <key>PI_KODI_SERVICE</key>
	        <string>$PI_KODI_SERVICE</string>
	        <key>PI_KODI_HOME</key>
	        <string>$PI_KODI_HOME</string>
	        <key>NO_COLOR</key>
	        <string>1</string>
	    </dict>
	    <key>RunAtLoad</key>
	    <true/>
	    <key>KeepAlive</key>
	    <true/>
	    <key>StandardOutPath</key>
	    <string>$GUARD_LOG</string>
	    <key>StandardErrorPath</key>
	    <string>$GUARD_LOG</string>
	</dict>
	</plist>
	PLIST

	launchctl bootout "gui/$(id -u)/$GUARD_LABEL" >/dev/null 2>&1 || true
	if launchctl bootstrap "gui/$(id -u)" "$GUARD_PLIST" 2>/dev/null; then
		ok "Strazca bezi."
	elif launchctl load "$GUARD_PLIST" 2>/dev/null; then
		ok "Strazca bezi (starsim sposobom)."
	else
		die "launchctl odmietol nacitat $GUARD_PLIST"
	fi

	echo
	dim "  Odteraz plati: ked na Macu nabehne Kodi, Kodi na Pi sa vypne -"
	dim "  aj ked ho spustis z Docku a nie cez kodi-switch.sh."
	dim "  Log: $GUARD_LOG"
	dim "  Vypnut:  $0 uninstall-guard"
}

cmd_uninstall_guard() {
	[ "$(uname -s)" = 'Darwin' ] || die "Tento prikaz sa spusta na macOS."
	launchctl bootout "gui/$(id -u)/$GUARD_LABEL" >/dev/null 2>&1 \
		|| launchctl unload "$GUARD_PLIST" >/dev/null 2>&1 || true
	rm -f "$GUARD_PLIST"
	ok "Strazca odinstalovany."
}

cmd_guard_status() {
	if launchctl list 2>/dev/null | grep -q "$GUARD_LABEL"; then
		ok "Strazca bezi."
	else
		warn "Strazca nebezi. Zapnes ho: $0 install-guard"
	fi
	if [ -f "$GUARD_LOG" ]; then
		echo
		dim "Poslednych 10 riadkov ($GUARD_LOG):"
		tail -n 10 "$GUARD_LOG" | sed 's/^/  /'
	fi
}

# ================================================================== all =====

cmd_all() {
	cmd_info
	echo
	cmd_install
	echo
	cmd_sync
	echo
	say "Hotovo."
	dim "  Prihlasovacie udaje Stream Cinema:  $0 creds"
	dim "  Prepinanie Pi <-> Mac:              ./kodi-switch.sh mac|pi|status"
	echo
	say "Este zapni strazcu, aby vylucnost platila aj pri spusteni z Docku:"
	dim "  $0 install-guard"
}

# ================================================================ usage =====

usage() {
	cat <<-EOF
	kodi-mac-clone - spravi na Macu rovnake Kodi ako je na Raspberry Pi

	Pouzitie: $(basename "$0") <prikaz>

	  setup-ssh   jednorazovo skopiruje SSH kluc na Pi (aby netreba heslo)
	  info        vypise co je na Pi: verzia Kodi, skin, zoznam doplnkov
	  creds       vypise prihlasovacie MENO a HESLO pre Stream Cinema
	  install     nainstaluje na Mac rovnaku verziu Kodi ako ma Pi
	  sync        prenesie doplnky a nastavenia z Pi na Mac
	  all         info + install + sync
	  uuid        zrovna system.uuid na Macu s tym na Pi (a zalohuje ho)
	  uuid show   ukaze uuid na Pi, na Macu a v zalohe
	  uuid restore  zapise na Mac uuid zo zalohy (ked je Pi nedostupne)

	  install-guard    strazca: ked na Macu nabehne Kodi, vypne Kodi na Pi
	  uninstall-guard  vypne strazcu
	  guard-status     ci strazca bezi + poslednych par riadkov logu

	Premenne prostredia:
	  PI_HOST          adresa Pi (napr. 192.168.1.50 alebo libreelec.local)
	  PI_USER          pouzivatel na Pi (default: root)
	  KODI_MAJOR       vynuti verziu Kodi pri 'install' (napr. 21)
	  SKIP_THUMBNAILS  pri 'sync' neprenasa cache obrazkov
	  SC_UUID_DIR      kam sa zalohuje system.uuid
	                   (default: ~/Library/Application Support/kodi-mac-clone)
	  ASSUME_YES       neptat sa na potvrdenia

	Pi a Mac nesmu mat Kodi zapnute naraz - na prepinanie sluzi
	./kodi-switch.sh
	EOF
}

case "${1:-}" in
	setup-ssh)       cmd_setup_ssh ;;
	info)            cmd_info ;;
	creds)           cmd_creds ;;
	install)         cmd_install ;;
	sync)            cmd_sync ;;
	all)             cmd_all ;;
	uuid)            shift; cmd_uuid "$@" ;;
	install-guard)   cmd_install_guard ;;
	uninstall-guard) cmd_uninstall_guard ;;
	guard-status)    cmd_guard_status ;;
	-h|--help|help|'') usage ;;
	*)               usage; exit 1 ;;
esac
