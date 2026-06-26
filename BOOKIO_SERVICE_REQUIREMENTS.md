# Rezervačná služba typu Bookio — analýza požiadaviek a odhad práce

> Multi-tenant rezervačné **SaaS** (ako Bookio), staviané **solo / s pomocou AI**.
> MVP must-have: **viac zamestnancov/zdrojov**, **online platby & zálohy**, **SMS + e-mail notifikácie**.
>
> Dokument je vstupom do vetvy `claude/bookio-service-requirements-qq8lk7`. Slúži ako podklad na rozhodnutie, nie ako finálna špecifikácia.

---

## 1. Čo je vlastne Bookio (a čo budeš stavať)

Bookio je online rezervačný systém, kde si koncový zákazník vyberie službu, termín a zamestnanca, a firma (kaderníctvo, ambulancia, kozmetika, autoservis, reštaurácia…) spravuje svoj kalendár, služby a platby. Z technického pohľadu staviaš **multi-tenant SaaS**:

- **viacero firiem (tenantov)** v jednej aplikácii, dátovo izolovaných,
- každá firma má svoj **verejný rezervačný web/widget**,
- **administračný panel** pre firmu (kalendár, služby, zamestnanci, klienti),
- **platobnú vrstvu** (zálohy/platby kartou),
- **notifikácie** (e-mail + SMS),
- **fakturáciu samotného SaaS** (firmy platia tebe predplatné).

To posledné je dôležité: pri SaaS staviaš **dva produkty naraz** — rezervačný systém *a* biznis okolo neho (registrácia firiem, predplatné, billing). To je hlavný dôvod, prečo je multi-tenant 3–4× väčší kus práce než „rezervačný systém pre jeden podnik".

---

## 2. Rozsah po funkčných blokoch

### 2.1 Verejná rezervačná časť (pre koncových zákazníkov firmy)
- Výber služby → zamestnanca/zdroja → termínu z voľných slotov
- Výpočet voľných slotov (dĺžka služby, otváracie hodiny, prestávky, kolízie, buffer medzi rezerváciami)
- Rezervačný formulár (meno, telefón, e-mail, poznámka, GDPR súhlas)
- Záloha/platba kartou pred potvrdením
- Potvrdenie + možnosť zrušiť/preložiť cez link
- Embed widget (iframe / JS snippet) na vlastný web firmy
- Vlastná subdoména alebo cesta: `firma.tvojadomena.sk`

### 2.2 Admin panel firmy
- **Kalendár** (deň/týždeň/zamestnanec), drag & drop, ručné rezervácie
- **Služby** — názov, dĺžka, cena, kategória, priradenie zamestnancom
- **Zamestnanci / zdroje** — pracovný čas, dovolenky, individuálne služby
- **Klienti (CRM)** — história, kontakt, no-show príznak
- **Otváracie hodiny, sviatky, blokácie**
- **Reporty** — obsadenosť, tržby, no-show rate
- Roly a práva (majiteľ vs. zamestnanec)

### 2.3 Platby
- Integrácia platobnej brány (Stripe / GoPay / Comgate / Adyen)
- Záloha % alebo plná suma pri rezervácii
- Refundácie pri zrušení podľa storno pravidiel
- Prepojenie platby s konkrétnou rezerváciou (webhooky)

### 2.4 Notifikácie
- E-mail: potvrdenie, pripomienka, zrušenie (transakčný e-mail — Resend/Postmark/SES)
- SMS: pripomienka 24/2h vopred, potvrdenie (Twilio / brána SMS s SK/CZ číslami)
- Plánovač (cron/queue) na časované pripomienky
- Šablóny a logy odoslaných správ

### 2.5 SaaS / platforma (to, čo „nevidno", ale musí byť)
- Registrácia a onboarding firmy, multi-tenant izolácia dát
- **Predplatné a billing** pre firmy (Stripe Billing — tarify, trial, faktúry)
- Autentifikácia, pozvánky členov tímu
- Super-admin (ty) — prehľad firiem, podpora, metriky
- GDPR — export/zmazanie údajov, súhlasy, retencia
- Audit log, zálohy DB, monitoring

---

## 3. Odporúčaný technologický stack (pre solo + AI)

Cieľ: **jeden jazyk, málo pohyblivých častí, veľa hotových služieb**, aby si nestrácal čas infraštruktúrou.

| Vrstva | Odporúčanie | Prečo |
|---|---|---|
| Full-stack framework | **Next.js (TypeScript)** | jeden jazyk FE+BE, AI ho dobre pozná, rýchle MVP |
| DB | **PostgreSQL** (Supabase / Neon) | relačná, row-level security pre multi-tenant |
| ORM | **Prisma / Drizzle** | typovo bezpečné, rýchle modelovanie |
| Auth | **Clerk / Supabase Auth / Auth.js** | hotové, šetrí týždne |
| Platby firiem (predplatné) | **Stripe Billing** | tarify, trial, faktúry out-of-the-box |
| Platby zákazníkov (zálohy) | **Stripe** (alebo GoPay/Comgate pre SK/CZ) | webhooky, refundy |
| E-mail | **Resend / Postmark** | transakčné e-maily, dobrá doručiteľnosť |
| SMS | **Twilio** (globál) alebo SK/CZ brána | pripomienky |
| Queue / cron | **Inngest / QStash / Vercel Cron** | časované pripomienky bez vlastného servera |
| Hosting | **Vercel + managed Postgres** | nulová správa serverov |

> Alternatíva ak vieš Python: FastAPI + React. Ale pre solo MVP je „jeden jazyk" (TypeScript end-to-end) rýchlejší.

---

## 4. Dátový model (jadro)

```
Organization (tenant)  ──< Membership >── User
Organization ──< Service
Organization ──< Resource/Staff
Service >──< Staff           (ktorý zamestnanec robí ktorú službu)
Staff ──< WorkingHours / TimeOff
Organization ──< Customer
Booking { service, staff, customer, start, end, status, price }
Booking ──< Payment { provider, amount, status, refund }
Booking ──< Notification { channel, template, sentAt, status }
Subscription { org, plan, status }   // billing samotného SaaS
```

Najťažšia logika nie je v modeli, ale v **engine na výpočet voľných slotov** (otváracie hodiny × dĺžka služby × existujúce rezervácie × dovolenky × buffer × časové pásmo × súbežné zdroje). Tam pôjde reálne najviac ladenia.

---

## 5. Odhad práce (solo vývojár + AI asistencia)

Odhad v **človekohodinách**. „S AI" počíta s tým, že AI generuje boilerplate, ale **logiku, testy a integrácie musíš overiť ty** — preto úspora nie je 10×, reálne ~30–40 %.

| Blok | Bez AI (h) | Solo + AI (h) |
|---|---:|---:|
| Projekt setup, auth, multi-tenant základ | 40 | 24 |
| Dátový model + admin CRUD (služby, zamestnanci, klienti) | 70 | 45 |
| **Engine voľných slotov** (jadro, edge cases, testy) | 90 | 65 |
| Kalendár UI (deň/týždeň, drag & drop) | 70 | 45 |
| Verejná rezervácia + embed widget | 60 | 38 |
| Platby zákazníka (záloha, webhooky, refund) | 50 | 32 |
| Notifikácie e-mail + SMS + plánovač pripomienok | 45 | 28 |
| Billing predplatného (Stripe Billing, tarify, trial) | 40 | 26 |
| Reporty, roly/práva, nastavenia | 35 | 22 |
| GDPR, audit log, zálohy, monitoring | 30 | 20 |
| Testovanie, QA, bug-fixing, polish | 70 | 48 |
| DevOps, CI/CD, doménová infraštruktúra | 25 | 15 |
| **SPOLU** | **~625 h** | **~408 h** |

### Prepočet na kalendárny čas (solo + AI)
- **Full-time (40 h/týž):** ~408 h ≈ **10–12 týždňov** (2,5–3 mesiace) na solídne MVP.
- **Part-time (15 h/týž):** ≈ **7–8 mesiacov**.
- **„Tenký" MVP** (1 zamestnanec na firmu, len e-mail, platba neskôr, bez reportov): viem rozsah stlačiť na **~150–180 h ≈ 4–5 týždňov full-time** — odporúčaný štart, viď fázovanie nižšie.

> Pozn.: tieto čísla sú pre niekoho, kto vie programovať. Ak sa to učíš popri tom, počítaj 1,5–2× viac a ráta s tým, že engine slotov a Stripe webhooky budú bolieť najviac.

---

## 6. Odporúčané fázovanie (aby si mal čo najskôr živý produkt)

**Fáza 0 — Tenký MVP (~4–5 týž. full-time)**
Multi-tenant + auth, služby, 1–N zamestnancov, engine slotov, verejná rezervácia, e-mail potvrdenie. Cieľ: prvá reálna firma rezervuje.

**Fáza 1 — Monetizácia (~3–4 týž.)**
Stripe zálohy zákazníkov + Stripe Billing predplatné firiem. Teraz to zarába.

**Fáza 2 — Retencia (~2–3 týž.)**
SMS pripomienky, no-show handling, kalendár drag & drop, reporty.

**Fáza 3 — Škálovanie (priebežne)**
Widget na cudzie weby, viac platobných brán (GoPay/Comgate pre SK/CZ trh), Google Calendar sync, mobilná PWA, viacjazyčnosť.

---

## 7. Mesačné prevádzkové náklady (rádovo, na štart)

| Položka | €/mesiac (štart) |
|---|---|
| Hosting (Vercel/podobné) | 0–20 |
| Postgres (Supabase/Neon) | 0–25 |
| Auth (Clerk free tier → platený) | 0–25 |
| E-mail (Resend/Postmark) | 0–15 |
| SMS (Twilio) | platíš za správu (~0,07 €/SMS SK) |
| Stripe | % z transakcie (~1,4 % + 0,25 € EU karty) |
| Doména | ~1 €/mes |
| **Štart spolu** | **~10–60 €/mes + variabilné SMS/platby** |

Náklady rastú lineárne s počtom firiem — čo je v poriadku, lebo vtedy už máš tržby z predplatného.

---

## 8. Hlavné riziká a na čo si dať pozor

1. **Engine voľných slotov** — najviac edge-case bugov (časové pásma, letný/zimný čas, súbežné rezervácie, buffer). Napíš si naň poriadne testy.
2. **Idempotencia platobných webhookov** — Stripe pošle event aj viackrát; bez ochrany vznikajú duplicitné rezervácie/platby.
3. **Multi-tenant izolácia** — jeden zlý dotaz a firma vidí cudzie dáta. Použi row-level security a testuj to.
4. **Doručiteľnosť e-mailov/SMS** — SPF/DKIM, inak končíš v spame; SMS brána musí podporovať SK/CZ čísla a alfanumerický odosielateľ.
5. **GDPR** — pracuješ s osobnými údajmi zákazníkov tretích firiem; potrebuješ spracovateľské zmluvy, súhlasy, retenciu, právo na zmazanie.
6. **Konkurencia** — Bookio, Reservio, Reenio, Calendly sú etablovaní. Diferencuj sa nikou (konkrétne odvetvie / lokálny trh / cena), nie „to isté lacnejšie".

---

## 9. Zhrnutie odpovede na tvoju otázku

**Čo potrebuješ:** multi-tenant web aplikáciu (Next.js + Postgres), auth, engine voľných slotov, admin kalendár, verejnú rezerváciu, Stripe na zálohy aj predplatné firiem, e-mail + SMS notifikácie a SaaS billing/onboarding.

**Koľko programovania:** solídne MVP so všetkými tromi must-have funkciami ≈ **400 h práce ≈ 2,5–3 mesiace full-time** solo s AI. **Tenký MVP na prvých zákazníkov ≈ 150–180 h ≈ 4–5 týždňov** — to je cesta, ktorú odporúčam začať (Fáza 0), a platby/SMS dorobiť hneď potom.

**Najlacnejší test trhu:** kým napíšeš riadok kódu, over dopyt na 5–10 reálnych firmách. Ak nechceš stavať od nuly, dá sa Fáza 0 dočasne nahradiť no-code nástrojmi (Reservio/Calendly) a kód písať až keď máš platiacich záujemcov.
