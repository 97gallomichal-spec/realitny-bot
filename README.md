# Realitný bot

Automatický vyhľadávač bytov na kúpu v Bratislave. Každú hodinu prejde realitné
portály, nové byty zakreslí na mapu a pošle e-mailom.

**Toto je samostatný projekt, s appkou Tower Finance nemá nič spoločné.**

**Mapa s výsledkami:** https://97gallomichal-spec.github.io/realitny-bot/

## Čo bot hľadá (predvolené)
- **Lokalita:** len Bratislava (všetky mestské časti)
- **Cena:** zbiera do 400 000 €, na stránke predvolene do 250 000 €, v e-maile do 200 000 €
- **Typy:** garsónka, dvojgarsónka, 1-izbový, 2-izbový
- **Stav:** e-mail posiela len pôvodný stav a neuvedený stav. Na mape sa dajú
  zapnúť aj zrekonštruované a novostavby.

Kritériá sa menia v súbore [`config.py`](config.py).

## Prenájom
Na stránke je prepínač **Kúpa / Prenájom** (odkaz `…/realitny-bot/?prenajom`).
Bot zbiera aj byty na prenájom (rovnaké typy, do 1 500 €/mes., nastaviteľné v `config.py`).

Pri prenájme stránka ukazuje **cenu aj s energiami**. Energie zisťuje takto:
1. z poľa „energie“ na Nehnuteľnosti.sk,
2. inak z textu inzerátu (napr. „+ energie 150 €“, „zálohy na energie cca 120 eur“),
3. ak inzerát píše „vrátane energií“, ukáže „energie v cene“,
4. ak ich inzerát vôbec neuvádza, ukáže **odhad** podľa plochy bytu, vypočítaný z
   inzerátov, ktoré ich uvádzajú. Odhad je vždy zreteľne označený.

Posuvník „Spolu do“ aj zoradenie „Najlacnejšie“ počítajú s nájmom aj energiami.

## Portály
| Portál | Ako sa číta |
|---|---|
| Nehnuteľnosti.sk | filtruje priamo na portáli (typ, cena, Bratislava) a zoradí od najnovších |
| TopReality.sk | filtruje priamo na portáli, mimo Bratislavy sa vyhodí |
| Bazoš | cena na portáli, typ bytu sa určí z textu |
| Reality.sk | vypnutý, má tie isté inzeráty ako Nehnuteľnosti.sk |

Ten istý byt na viacerých portáloch sa zobrazí raz (rovnaká plocha, mestská časť a cena ±1 %),
s odkazmi na všetky portály.

## Mapa
- Každý byt je na mape cenovkou. Poloha je podľa ulice z inzerátu (OpenStreetMap).
  Keď inzerát ulicu neuvádza, cenovka je čiarkovaná a stojí približne v mestskej časti.
- Po kliknutí na byt sa na mape zvýrazní celá jeho ulica.
- Pri každom byte je cena za m² a porovnanie s mediánom jeho mestskej časti
  („−12 % oproti štvrti“).
- Bot si pamätá históriu cien, takže vidno **zlacnené** byty.
- Upozornenia z textu inzerátu: prízemie, podiel, dražba, nebytový priestor,
  družstevný byt, podkrovie.
- Obľúbené ★ a skryté ✕ sa pamätajú v prehliadači.
- Odkaz `…/realitny-bot/#ID_INZERÁTU` otvorí priamo daný byt (používa to e-mail).

## Ako to funguje
1. GitHub Actions spustí `scraper.py` každú hodinu (záložka **Actions**).
2. Každú hodinu sa skontrolujú len najnovšie inzeráty. Raz za 6 hodín sa portály
   prejdú celé, aby bot zistil zmeny cien a stiahnuté inzeráty.
3. Databáza je v `data/listings.json`, cache ulíc v `data/geocache.json`.
4. Stránka je `docs/index.html` a číta dáta z `docs/data.json`.
5. Ak sú nastavené e-mailové tajomstvá, nové byty prídu e-mailom aj s fotkou.

Ručné spustenie: `python scraper.py`. Plný zber: `python scraper.py --full`.

## Nastavenie e-mailu (voliteľné)
V **Settings → Secrets and variables → Actions** pridaj:
- `SMTP_USER`: tvoja Gmail adresa
- `SMTP_PASS`: Gmail **App Password** (nie bežné heslo)
- `MAIL_TO`: kam posielať (môže byť rovnaká adresa)

## Stránka s výsledkami
Musí byť zapnuté **Settings → Pages → Deploy from a branch → `main` / `docs`**.
