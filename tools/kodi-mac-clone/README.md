# kodi-mac-clone

Nastroj, ktory na **Macu** postavi rovnake Kodi, ake bezi na **Raspberry Pi**
(LibreELEC) — rovnaka verzia Kodi, rovnake doplnky, rovnaky skin, rovnake
prihlasenie do Stream Cinema — a zaroven strazi, aby **nikdy nebezali obe
naraz**.

Vsetko sa spusta na Macu. Na Pi sa chodi cez SSH, nic sa tam neinstaluje.

---

## 1. Priprava (raz)

### Na Raspberry Pi zapni SSH

V Kodi na Pi: **Settings → LibreELEC → Services → Enable SSH**.
Tam si zaroven pozri IP adresu: **Settings → LibreELEC → Connections**.

### Na Macu skopiruj SSH kluc

```sh
cd tools/kodi-mac-clone
export PI_HOST=192.168.1.50        # IP tvojho Pi (alebo libreelec.local)
./kodi-mac-clone.sh setup-ssh
```

Standardne heslo LibreELEC je `libreelec`. Po tomto kroku uz heslo netreba.

Aby si `PI_HOST` nemusel pisat stale dokola:

```sh
echo 'export PI_HOST=192.168.1.50' >> ~/.zshrc
```

---

## 2. Co je na Pi

```sh
./kodi-mac-clone.sh info
```

Vypise verziu Kodi, verziu LibreELEC, model Pi, aktivny skin, zoznam doplnkov
a zoznam doplnkov, ktore maju vlastne nastavenia.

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
/storage/.kodi/userdata/addon_data/plugin.video.stream-cinema/settings.xml
```

Kodi tam ma prihlasovacie udaje **v citatelnom texte** — ziadne sifrovanie,
ziadna klucenka. Skript vie precitat oba formaty, ktore Kodi pouziva
(`<setting id="x">hodnota</setting>` aj starsie `<setting id="x" value="y"/>`).

> **Pozor:** Kodi zapisuje nastavenia na disk az pri ukonceni. Ak na Pi Kodi
> prave bezi a heslo si menil nedavno, najprv ho vypni
> (`./kodi-switch.sh off`) a az potom spusti `creds`.

---

## 4. Instalacia Kodi na Mac

```sh
./kodi-mac-clone.sh install
```

Zisti verziu Kodi na Pi a stiahne **presne tu istu major verziu** z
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
> `/snapshots/`. Ak by Pi bezalo na 22, skript to povie a odporuci 21.

Ak chces verziu vynutit rucne:

```sh
KODI_MAJOR=21 ./kodi-mac-clone.sh install
```

---

## 5. Prenos profilu z Pi na Mac

```sh
./kodi-mac-clone.sh sync
```

Pred zapisom si spravi **zalohu** doterajsieho profilu do
`~/Library/Application Support/Kodi.zaloha-<datum>`.

### Co sa prenasa

| Co | Preco |
|---|---|
| `userdata/addon_data/` cele | vsetky nastavenia doplnkov vratane prihlasenia do Stream Cinema |
| doplnky z `addons/` (len cisto Python) | plugin.video.*, service.*, skin.*, repository.* |
| `sources.xml`, `mediasources.xml` | zdroje suborov |
| `favourites.xml` | oblubene |
| `profiles.xml`, `advancedsettings.xml` | profily a rozsirene nastavenia |
| `keymaps/` | vlastne klavesove skratky |
| `Database/MyVideos*.db`, `MyMusic*.db` | kniznica + co uz mas pozrete |
| vybrane casti `guisettings.xml` | skin, tema, jazyk, nastavenie titulkov |

### Co sa zamerne NEPRENASA

| Co | Preco |
|---|---|
| doplnky, ktorych `<platform>` neobsahuje `all` / `osx` / `osx-arm64` | Kodi ich na macOS **ticho zahodi** — nikde sa neukazu a nic nenapise |
| doplnky obsahujuce `.so` / `.dylib` | su skompilovane pre ARM Linux; ak sa navyse tvaria ako `platform=all`, vedia Kodi zhodit |
| `inputstream.*`, `peripheral.*`, `pvr.*`, `game.*`, `vfs.*`, `visualization.*` … | macOS build Kodi si prinasa vlastne |
| `service.libreelec.*`, `os.*`, `driver.*`, `virtual.*` | existuju len na LibreELEC |
| `guisettings.xml` ako celok | obsahuje zvukovu kartu, rozlisenie a HW dekodovanie z Raspberry — na Macu by robilo problemy |
| `Database/Textures*.db`, `Addons*.db` | patria k inej sade doplnkov a inej platforme |

Triedenie doplnkov robi rovnaka logika, aku pouziva samotne Kodi
(`PlatformSupportsAddon`): na macOS prejdu len tokeny `all`, `osx` a podla
procesora `osx-arm64`/`osxarm64` alebo `osx-x86_64`/`osx64`.

Z `guisettings.xml` sa preberaju len tieto skupiny nastaveni:
`lookandfeel.*`, `subtitles.*`, `filelists.*`, `myvideos.*`, `videolibrary.*`,
`musiclibrary.*`, `slideshow.*`, `weather.*` a jazykove `locale.*`.
Vsetko ostatne (zvuk, obraz, siet, napajanie) si Mac drzi svoje.

### Vsetko naraz

```sh
./kodi-mac-clone.sh all      # info + install + sync
```

---

## 6. Prepinanie Pi ↔ Mac

Stream Cinema / Webshare ucet znesie iba jedno prihlasene zariadenie naraz.
Preto sa Kodi nespusta rucne, ale cez prepinac — ten druhe zariadenie najprv
vypne a az potom to zvolene zapne:

```sh
./kodi-switch.sh status   # kde co bezi
./kodi-switch.sh mac      # vypne Kodi na Pi, zapne na Macu
./kodi-switch.sh pi       # ukonci Kodi na Macu, zapne na Pi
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

> Na Pi sa Kodi zapina a vypina cez `systemctl start|stop kodi`, cize samotny
> Raspberry ostava zapnuty a dostupny cez SSH — vypina sa iba Kodi.

---

## 7. Ked nieco nejde

**„Nepodarilo sa spojit s Raspberry Pi"**
SSH nie je zapnute alebo je zla adresa. Skontroluj
**Settings → LibreELEC → Services → Enable SSH** a spusti znova
`./kodi-mac-clone.sh setup-ssh`.

**„Potrebujem python3"**
XML sa spracuva Pythonom — prednostne tym na Pi, takze bezne to netreba riesit.
Ak by python3 chybal aj tam, na Macu ho doinstalujes cez
`xcode-select --install`.

**Po `sync` sa Kodi na Macu tvari divne**
Vrat zalohu:

```sh
rm -rf ~/Library/Application\ Support/Kodi
mv ~/Library/Application\ Support/Kodi.zaloha-<datum> ~/Library/Application\ Support/Kodi
```

**Doplnky su nainstalovane, ale vypnute**
V Kodi: **Doplnky → Moje doplnky** a zapni ich. Kodi si doplnky najdene na
disku registruje pri starte, ale zapnutie si niekedy pyta rucne.

**Stream Cinema hlasi, ze ucet je prihlaseny inde**
Bezia obe Kodi naraz. `./kodi-switch.sh status` a potom `mac` alebo `pi`.
