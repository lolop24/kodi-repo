# Agent Prompt: 42po.lol Kodi Repository Management

## Čo je tento repozitár

Kodi addon repozitár dostupný na `https://42po.lol`. GitHub: `https://github.com/lolop24/kodi-repo`.
Zverejnená je vetva `master` (Kodi číta `raw.githubusercontent.com`, stránka je `https://42po.lol`).

Zoznam addonov a verzií je v `addons.xml`, popisy v `index.html`.

---

## Ako pridať / aktualizovať addon

Presný postup je v `PRIDANIE_ADDONU.md`. V skratke:

1. Uprav zdrojové súbory v `<addon-id>/` (pri `service.subtitles.titdeepl-localsub` a `service.lolop-logsender` v `<addon-id>/<addon-id>/`).
2. Zvýš `version` v `addon.xml` a doplň `<news>`.
3. Spusti `python3 update_repo.py`: vytvorí zip, skontroluje ho a regeneruje `addons.xml`, `addons.xml.md5` a verzie v `index.html`.
4. Commitni a po súhlase pushni na `master`. Push je zverejnenie pre všetkých používateľov.

---

## Požiadavky na addon.xml

```xml
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<addon id="plugin.video.nazov"
       name="Zobrazený názov"
       version="1.0.0"
       provider-name="lolop24">
    <requires>
        <import addon="xbmc.python" version="3.0.0"/>
        <import addon="xbmc.addon" version="21.0.0"/>
    </requires>
    <extension point="xbmc.python.pluginsource" library="default.py">
        <provides>video</provides>
    </extension>
    <extension point="xbmc.addon.metadata">
        <summary lang="sk">Krátky popis</summary>
        <description lang="sk">Dlhší popis</description>
        <platform>all</platform>
        <license>GPL-2.0-only</license>
    </extension>
</addon>
```

Typy addonov:
| Typ | Extension point |
|-----|----------------|
| Video plugin | `xbmc.python.pluginsource` + `<provides>video</provides>` |
| Titulky | `xbmc.subtitle.module` |
| Služba | `xbmc.service` |

---

## Overenie po nahraní

`https://raw.githubusercontent.com/lolop24/kodi-repo/master/addons.xml` musí obsahovať nové verzie
(GitHub ho drží v medzipamäti asi 5 minút) a každý `<addon-id>/<addon-id>-<verzia>.zip` sa musí dať stiahnuť.

---

## Dôležité pravidlá

1. **NIKDY** neupravuj `addons.xml` ručne, generuje sa zo súborov `addon.xml`.
2. **NIKDY** nemeň zip verzie, ktorá už bola zverejnená. Každá zmena znamená vyššiu verziu.
3. Staré zipy môžu ostať v priečinku, Kodi berie verziu z `addons.xml`.
4. Do repozitára nepatria API kľúče, tokeny ani heslá, ani ako predvolené hodnoty v `settings.xml`.
