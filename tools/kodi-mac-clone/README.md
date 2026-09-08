# kodi-mac-clone

Nastroj, ktory na **Macu** postavi rovnake Kodi, ake bezi na tvojom **serveri**
— rovnaka verzia Kodi, rovnake doplnky, rovnaky skin, rovnake prihlasenie do
Stream Cinema — a zaroven strazi, aby **nikdy nebezali obe naraz**.

Vsetko sa spusta na Macu. Na server sa chodi cez SSH, nic sa tam neinstaluje.

Funguje na **Ubuntu Serveri** aj na **LibreELEC**. Cesty, pouzivatel, nazov
systemd sluzby aj potreba `sudo` sa **zistuju automaticky** — lisia sa distro
od distra:

| | Ubuntu Server | LibreELEC |
|---|---|---|
| SSH meno | `ubuntu` (alebo tvoje) | `root` |
| Kodi profil | `~/.kodi` | `/storage/.kodi` |
| sluzba | `kodi.service` a pod. | `kodi.service` |
| `systemctl` | cez `sudo` | priamo |

Ak by nieco nenaslo, prebijes to rucne:
`PI_USER`, `PI_KODI_HOME`, `PI_KODI_SERVICE`.

---

## 1. Priprava (raz)

### Na serveri musi bezat SSH

Na **Ubuntu Serveri** bezi `sshd` standardne — netreba nic robit. Prihlasis sa
svojim beznym uctom (casto `ubuntu`).

Na **LibreELEC** je SSH standardne vypnute: v Kodi
**Doplnky → LibreELEC Configuration → Services → Enable SSH**; meno `root`,
heslo `libreelec`.

#### sudo pre systemctl (Ubuntu)

Na Ubuntu nie si root, takze `systemctl stop kodi` potrebuje `sudo`. Strazca
bezi na pozadi a heslo zadat nevie, preto mu to povol bez hesla:

```sh
echo "$USER ALL=(ALL) NOPASSWD: /bin/systemctl" | sudo tee /etc/sudoers.d/kodi-switch
```

(spusti to **na serveri**, nie na Macu). Bez toho bude prepinanie pytat heslo
a strazca nebude fungovat.

### Na Macu skopiruj SSH kluc

```sh
cd tools/kodi-mac-clone
export PI_HOST=192.168.1.50        # IP servera
export PI_USER=ubuntu              # SSH meno (na LibreELEC: root)
./kodi-mac-clone.sh setup-ssh
```

Po tomto kroku uz heslo netreba. `setup-ssh` na konci vypise, co na serveri
nasiel — profil, sluzbu a ci treba `sudo`. Skontroluj to.

Aby si to nemusel pisat stale dokola:

```sh
echo 'export PI_HOST=192.168.1.50' >> ~/.zshrc
echo 'export PI_USER=ubuntu'       >> ~/.zshrc
```

---

## 2. Co je na serveri

```sh
./kodi-mac-clone.sh info
```

Vypise distribuciu, procesor, cestu ku Kodi profilu, nazov systemd sluzby,
verziu Kodi, aktivny skin a zoznam doplnkov (aj tych s vlastnymi nastaveniami).

Verzia Kodi sa zistuje z `kodi --version` (skusa sa `kodi`,
`/usr/lib/kodi/kodi.bin` a dalsie cesty) — funguje aj ked Kodi bezi a
nepotrebuje GUI. Ak by to nevyslo, skusi sa `dpkg-query` a hlavicka
`kodi.log`. Odhad z verzie distribucie sa robi **iba na LibreELEC**; na Ubuntu
verzia systemu o Kodi nehovori nic.

---

## 3. Prihlasovacie udaje Stream Cinema

```sh
./kodi-mac-clone.sh creds
```

Vypise **iba meno a heslo**. Tokeny (`kraska.token`, `ws_token`,
`system.auth_token`, `kra_token`, trakt tokeny) a kontrolne sucty sa
zamerne nevypisuju.

Cita sa z:

```
<kodi-profil>/userdata/addon_data/plugin.video.stream-cinema/settings.xml
```

kde `<kodi-profil>` je `~/.kodi` na Ubuntu alebo `/storage/.kodi` na LibreELEC
(zisti sa sam).

Kodi tam ma prihlasovacie udaje **v citatelnom texte** — ziadne sifrovanie,
ziadna klucenka. Skript vie precitat oba formaty, ktore Kodi pouziva
(`<setting id="x">hodnota</setting>` aj starsie `<setting id="x" value="y"/>`).

> **Pozor:** Kodi zapisuje nastavenia na disk az pri ukonceni. Ak na serveri Kodi
> prave bezi a heslo si menil nedavno, najprv ho vypni
> (`./kodi-switch.sh off`) a az potom spusti `creds`.

---

## 4. Instalacia Kodi na Mac

```sh
./kodi-mac-clone.sh install
```

Zisti verziu Kodi na serveri a stiahne **presne tu istu major verziu** z
oficialneho zrkadla `https://mirrors.kodi.tv/releases/osx/<arch>/`
(pozor — `releases/darwin/` su iOS/tvOS balicky, nie macOS), namontuje DMG,
skopiruje `Kodi.app` do `/Applications` cez `ditto --noqtn` a overi verziu.

Detaily, ktore skript riesi za teba:

- **Rosetta**: v x86_64 shelle na Apple Silicone hlasi `uname -m` `x86_64`,
  takze by sa stiahol Intel build na M-cko. Skript to kontroluje cez
  `sysctl hw.optional.arm64`.
- **Starsie vydania** zrkadlo presuva do podadresara `old/` — hlada sa v oboch.
- **Gatekeeper**: `ditto --noqtn` nepreberie priznak karanteny, takze appka
  stiahnuta cez `curl` nabehne. Gatekeeper sa nikde nevypina — buildy Kodi su
  podpisane a notarizovane.
- **Licencne okno v DMG**: `hdiutil` by cakalo donekonecna, preto sa mu
  posiela `qn`.

Zamerne sa nepouziva `brew install --cask kodi` — brew instaluje vzdy
najnovsiu verziu, cask `kodi@21` neexistuje a `brew pin` vie verziu len
zmrazit, nie vratit spat. Skiny su na verziu citlive, takze rovnaka verzia
je dolezita.

> Kodi 22 (Piers) zatial nema stabilne vydanie — existuje len ako beta v
> `/snapshots/`. Ak by server bezal na 22, skript to povie a odporuci 21.

Ak chces verziu vynutit rucne:

```sh
KODI_MAJOR=21 ./kodi-mac-clone.sh install
```

---

## 5. Prenos profilu zo servera na Mac

```sh
./kodi-mac-clone.sh sync
```

Pred zapisom si spravi **zalohu** doterajsieho profilu do
`~/Library/Application Support/Kodi.zaloha-<datum>`.

### Poradie krokov

Nie je lubovolne — Kodi rozhoduje o zapnuti doplnku podla databazy
`Addons*.db`, **nie** podla toho, ci je priecinok na disku. Skopirovany
doplnok si Kodi pri starte zaregistruje, ale necha ho **vypnuty**. A keby sa
skin zapisal do `guisettings.xml` skor, nez je zapnuty, Kodi by ho nenacitalo,
spadlo by spat na Estuary a nastavenie by si prepisalo. Preto:

1. vypne Kodi na Macu aj na serveri (a pocka, kym naozaj skonci)
2. zazalohuje doterajsi profil na Macu
3. prenesie doplnky, `addon_data` a databazy
4. **spusti Kodi raz**, aby si nove doplnky zapisalo do `Addons*.db`, a vypne ho
5. v tej databaze doplnky **zapne** (`sqlite3`)
6. **az teraz** zluci `guisettings.xml` — skin uz je zapnuty, takze sa nacita

### Co sa prenasa

| Co | Preco |
|---|---|
| `userdata/addon_data/` cele | vsetky nastavenia doplnkov vratane prihlasenia do Stream Cinema |
| doplnky z `addons/` (len cisto Python) | plugin.video.*, service.*, skin.*, repository.* |
| `sources.xml`, `mediasources.xml` | zdroje suborov |
| `favourites.xml` | oblubene |
| `profiles.xml`, `advancedsettings.xml` | profily a rozsirene nastavenia |
| `keymaps/` | vlastne klavesove skratky |
| `Database/MyVideos*.db` | kniznica, co uz mas pozrete, kde si skoncil |
| `Database/MyMusic*.db` | hudobna kniznica |
| `Database/ViewModes*.db` | ako mas nastavene zobrazenie a triedenie |
| `Database/Textures*.db` + `Thumbnails/` | cache plagatov a obrazkov (`SKIP_THUMBNAILS=1` to preskoci) |
| `guisettings.xml` okrem denylistu | skin, jazyk, titulky, kniznica, sporic, cely vzhlad |

SQLite subory su bajtovo prenositelne medzi Linuxom a macOS a pri rovnakej
verzii Kodi sedia aj nazvy suborov, takze nebezi ziadna migracia schemy.

### Co sa zamerne NEPRENASA

| Co | Preco |
|---|---|
| doplnky, ktorych `<platform>` neobsahuje `all` / `osx` / `osx-arm64` | Kodi ich na macOS **ticho zahodi** — nikde sa neukazu a nic nenapise |
| doplnky obsahujuce `.so` / `.dylib` | su skompilovane pre Linux (a inu architekturu); ak sa navyse tvaria ako `platform=all`, vedia Kodi zhodit |
| `inputstream.*`, `peripheral.*`, `pvr.*`, `game.*`, `vfs.*`, `visualization.*` … | macOS build Kodi si prinasa vlastne |
| `service.libreelec.*`, `os.*`, `driver.*`, `virtual.*` | existuju len na LibreELEC (`driver.*` su navyse kernel moduly) |
| `Database/Addons*.db` | Kodi z nej pri prvom starte **vymaze** vsetky doplnky, ktore na Macu nie su — vratane repozitarov a ich cache — a naopak nechala by vypnute tie, co mali na serveri `enabled=0` |
| `Database/TV*.db`, `Epg*.db` | patria PVR doplnkom, ktore na Macu nebudu |
| z `guisettings.xml`: `audiooutput.*`, `videoscreen.*`, `window.*`, `services.*`, `powermanagement.*`, `videoplayer.use*` | viazane na hardver a siet Raspberry |
| zo Stream Cinema: `kraska.token`, `kraska.chsum`, `kra_token`, `kra_chsum`, `ws_token` | session kra.sk patri stroju, ktory ju vyrobil |

### Co Stream Cinema posiela na server

Zistene citanim kodu, ktory tieto nastavenia pouziva:

| Kam | Co ide |
|---|---|
| `GET stream-cinema.online/kodi…` | hlavicka `X-Uuid: <system.uuid>`, to iste este raz v query ako `uid=`, hlavicka `X-AUTH-TOKEN: <system.auth_token>`, verzia doplnku, jazyk a **id aktivneho skinu** |
| `POST api.kra.sk/api/user/login` | `{"data":{"username": kraska.user, "password": kraska.pass}}` — heslo **v citatelnom tvare** (v tele HTTPS, bez hashu) |
| `POST api.kra.sk/api/file/download` | `session_id` (`kraska.token`) + `ident` prave prehravaneho suboru |
| `wss://ws.stream-cinema.online` | trvale otvoreny socket, identifikovany cookie `uid=<system.uuid>` |

Do `stream-cinema.online` sa **neposiela** ziadny kra.sk token — tie dva svety
su oddelene.

### system.uuid: vzdy to, co je na serveri

**`system.uuid` na Macu sa vzdy nastavi na hodnotu, ktora je prave na serveri.**
Nemaze sa, negeneruje sa nove, neexistuje prepinac, ktory by to vypol.

Preco to tak musi byt: `system.uuid` je id instalacie a `system.auth_token` je
32-znakovy token, ktory si server vydava **vymenou prave za to uuid**. Patria
k sebe. Nove uuid so zdedenym tokenom je nesuladna dvojica a doplnok skonci
modalnym oknom:

> „Váš AUTH-TOKEN je neplatný. V následujícím menu vyberte existující token"

Kedze Pi a Mac nikdy nebezia naraz, navonok to ma byt **jedno zariadenie,
ktore sa presuva medzi strojmi**. Preto sa neprenasa len `system.uuid`, ale aj
`system.auth_token` a `system.auth_tokens`.

`sync` to na konci **overi** — precita uuid z Pi aj z Macu, a ak nesedia,
prepise Macu to z Pi a znovu skontroluje.

### Zaloha uuid

Uuid sa zalohuje **mimo Kodi profilu**, do:

```
~/Library/Application Support/kodi-mac-clone/stream-cinema-uuid.txt
~/Library/Application Support/kodi-mac-clone/stream-cinema-uuid.history
```

Zamerne mimo profilu: profil sa pri kazdom `sync` prepisuje a da sa stratit aj
preinstalaciou Kodi. Keby sa uuid stratilo, doplnok si vyrobi nove a **stare uz
nikde nie je** — server by ta videl ako uplne ine zariadenie.

Subory maju prava `600`. Historia je append-only, takze aj po zmene vidis
vsetky predchadzajuce hodnoty aj s casom a zdrojom.

```sh
./kodi-mac-clone.sh uuid           # zrovna Mac s Pi + zalohuje
./kodi-mac-clone.sh uuid show      # uuid na serveri, na Macu, v zalohe
./kodi-mac-clone.sh uuid restore   # zapise na Mac uuid zo zalohy
```

`uuid restore` je zachranna brzda pre pripad, ze by server dosluzil alebo bol
nedostupny — hodnota sa vtedy vezme zo zalohy.

Ak sa uuid oproti zalohe zmeni, skript to **nahlasi** a stara hodnota ostane
v historii.

### Session kra.sk sa maze vzdy

`kraska.token` a `kraska.chsum` sa pri prenose odstrania — doplnok sa prihlasi
menom a heslom nanovo. `kraska.chsum` sa navyse zvonka nikdy netrafi: doplnok
do hashu zapeka Python `repr` bajtov, takze vypocitana hodnota vzdy nesedi
a doplnok ju zahodi.

Triedenie doplnkov robi rovnaka logika, aku pouziva samotne Kodi
(`PlatformSupportsAddon`): na macOS prejdu len tokeny `all`, `osx` a podla
procesora `osx-arm64`/`osxarm64` alebo `osx-x86_64`/`osx64`.

`guisettings.xml` sa **kopiruje cely okrem toho denylistu** — nie naopak. Preto
sa prenesie aj sporic obrazovky, nastavenie kniznice a zvysok vzhladu, kym si
Mac necha svoju zvukovu kartu a rozlisenie. Zvlast dolezity je
`audiooutput.audiodevice`: retazec typu `ALSA:hdmi:CARD=vc4hdmi0` Kodi na macOS
neodmietne ani neopravi — pri kazdom starte len spadne na nahodne zariadenie a
v subore ostane zla hodnota navzdy.

> Pri zapise sa z prenesenych poloziek odstranuje atribut `default="true"`.
> Bez toho by Kodi hodnotu precitalo a hned zahodilo.

### Vsetko naraz

```sh
./kodi-mac-clone.sh all      # info + install + sync
```

---

## 6. Prepinanie server ↔ Mac

Prepinac spusta Kodi tak, ze druhe zariadenie najprv vypne a az potom to
zvolene zapne, takze nikdy nebezia obe naraz:

```sh
./kodi-switch.sh status   # kde co bezi
./kodi-switch.sh mac      # vypne Kodi na serveri, zapne na Macu
./kodi-switch.sh pi       # ukonci Kodi na Macu, zapne na serveri
./kodi-switch.sh off      # vypne obe
```

Odporucam si spravit aliasy:

```sh
cat >> ~/.zshrc <<'EOF'
export PI_HOST=192.168.1.50
alias kodi-mac='~/kodi-repo/tools/kodi-mac-clone/kodi-switch.sh mac'
alias kodi-pi='~/kodi-repo/tools/kodi-mac-clone/kodi-switch.sh pi'
alias kodi-stav='~/kodi-repo/tools/kodi-mac-clone/kodi-switch.sh status'
EOF
```

Potom uz len `kodi-mac` / `kodi-pi`.

> Na serveri sa Kodi zapina a vypina cez `systemctl start|stop <sluzba>`
> (nazov sa zisti automaticky), cize samotny server ostava zapnuty a dostupny
> cez SSH — vypina sa iba Kodi.
>
> Zabit proces cez `kill` nestaci, ak ma unit `Restart=always` (LibreELEC ma
> `RestartSec=2`, takze Kodi sa o dve sekundy vrati). Vynimkou z `Restart=` je
> iba `systemctl stop`. Skript navyse caka, kym unit naozaj prejde do
> `inactive` — `systemctl stop` sa vracia skor, nez Kodi doflushuje
> `guisettings.xml` a databazy (`TimeoutStopSec` byva 30 s).
>
> Ak Kodi na serveri **nebezi ako systemd sluzba**, skript to povie a pouzije
> `pkill`. To je menej spolahlive — ak Kodi nieco restartuje, vrati sa.

### Strazca — vylucnost aj bez prepinaca

Prepinac funguje len vtedy, ked ho pouzijes. Ak Kodi spustis z Docku alebo
Finderu, obide sa. Preto je tu strazca:

```sh
./kodi-mac-clone.sh install-guard     # zapne
./kodi-mac-clone.sh guard-status      # ci bezi + poslednych par riadkov logu
./kodi-mac-clone.sh uninstall-guard   # vypne
```

Nainstaluje sa ako launchd agent (`~/Library/LaunchAgents/lol.42po.kodi-guard.plist`)
a robi toto:

- kazdych 5 s sa lokalne pozrie (`pgrep`, ziadna siet), ci na Macu bezi Kodi
- ked Kodi na Macu **nabehne**, hned vypne Kodi na serveri
- kym Kodi na Macu bezi, kazdych 60 s preveri aj server — takze ked sa server
  medzitym restartuje a Kodi tam nabehne, zase ho vypne
- ked sa server neda dosiahnut alebo vypnut, **napise ti to notifikaciou** a zapise
  do `~/Library/Logs/kodi-guard.log`

Kodi na Macu strazca **nikdy nezabija** — vypinat ti film uprostred by bolo
horsie ako problem, ktory riesi.

A z druhej strany: `./kodi-switch.sh mac` odmietne spustit Kodi na Macu, ked je
server nedostupny, lebo vtedy sa neda overit, ze tam Kodi nebezi.

---

## 7. Ked nieco nejde

**„Nepodarilo sa spojit so serverom"**
Zla adresa alebo meno, alebo nebezi sshd. Skus
`PI_HOST=<ip> PI_USER=<meno> ./kodi-mac-clone.sh setup-ssh`.
Na LibreELEC este skontroluj **LibreELEC Configuration → Services → Enable SSH**.

**„Potrebujem python3"**
XML sa spracuva Pythonom — prednostne tym na serveri, takze bezne to netreba
riesit. Ak by python3 chybal aj tam, na Macu ho doinstalujes cez
`xcode-select --install`.

**„Na serveri som nenasiel Kodi profil"**
Zadaj cestu rucne: `export PI_KODI_HOME=/home/xxx/.kodi`.
Najdes ju na serveri cez `ls -d ~/.kodi`.

**„ziadna systemd sluzba"**
Zisti, ako sa Kodi na serveri spusta: `systemctl list-units | grep -i kodi`.
Ked unit existuje pod inym menom, zadaj ho: `export PI_KODI_SERVICE=xxx.service`.

**Po `sync` sa Kodi na Macu tvari divne**
Vrat zalohu:

```sh
rm -rf ~/Library/Application\ Support/Kodi
mv ~/Library/Application\ Support/Kodi.zaloha-<datum> ~/Library/Application\ Support/Kodi
```

**Doplnky su nainstalovane, ale vypnute**
Toto ma riesit krok 5 (`sqlite3` zapne riadky v `Addons*.db`). Ak by `sqlite3`
na Macu chybal alebo by sa zapis nepodaril, skript to povie a doplnky zapnes
rucne: **Doplnky → Moje doplnky**.

**Skin sa vratil na Estuary**
Znamena to, ze `lookandfeel.skin` sa zapisal skor, nez bol skin zapnuty. Zapni
skin v **Doplnky → Moje doplnky → Vzhlady**, potom pusti `sync` este raz —
alebo skin proste nastav rucne v **Nastavenia → Rozhranie → Vzhlad**.

**Stream Cinema nechce prihlasit**
Vypni Kodi na serveri (`./kodi-switch.sh off`), spusti `creds` a porovnaj, ci meno
a heslo sedia s tym, co mas na Macu v nastaveniach doplnku. Kodi zapisuje
nastavenia az pri ukonceni, takze pri beziacom Kodi mozes citat stare hodnoty.

**Mas na serveri viac Kodi profilov**
Prenasa sa iba hlavny profil. Nastavenia dalsich profilov su na serveri v
`userdata/profiles/<meno>/addon_data/` — tie si prenes rucne. Skript ta na to
pri `sync` upozorni.
