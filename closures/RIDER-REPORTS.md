# Hlášení uzavírek z kamery na kole

Kamera v EuroVelo Nav (`kamera.html`) posílá hlášení na `nexisrail.cz/eurovelo/report.php`.
Do aplikace se nic nedostane samo. Každé hlášení zkontroluje týdenní úloha Claude
a jen ověřená uzavírka se zapíše do `closures/manual.json`.

## Načtení
Klíč posílej v hlavičce `X-Review-Key: <KLÍČ>` (nezůstane v logu serveru); `?key=` funguje taky.
- Seznam nových hlášení: `GET https://www.nexisrail.cz/eurovelo/report.php?key=<KLÍČ>&status=new`
- Fotka: `GET …/report.php?key=<KLÍČ>&photo=<id>` (ulož si ji a prohlédni ji přes Read)
- Po rozhodnutí: `GET …/report.php?key=<KLÍČ>&done=<id>&verdict=added|rejected|duplicate&why=<krátce proč>`

Každé hlášení obsahuje: polohu, směr jízdy (`heading`) a směr trasy (`route_bearing`),
cestu z OpenStreetMap, po které jezdec jel (`way`: id + tagy), a cesty v okolí (`near_ways`).

## Jak ověřit (vše musí platit, jinak `rejected`)
1. **Na fotce je opravdu uzavírka**: značka B1 (zákaz vjezdu všech vozidel), B2 (zákaz vjezdu),
   B11 (zákaz vjezdu jízdních kol), Z2 (zábrana), tabule „uzavírka“, nebo zábradlí/oplocení, které
   cestu fyzicky zavírá. Rozmazaný, tmavý nebo zamlžený snímek, kapky na objektivu nebo nic vidět = `rejected`
   (chyba kamery, ne uzavírka).
2. **Je zavřená ta správná cesta.** Když vedle sebe vede silnice a cyklostezka (nebo cesty na dvou
   březích řeky), uzavírka musí platit pro `way`, po které trasa vede, ne pro souběžnou cestu
   z `near_ways`. Kontroluj, na které straně a ke které cestě značka stojí (podle fotky,
   směru `heading` a mapy OSM nebo mapy.com). Zavřená silnice vedle otevřené cyklostezky = `rejected`.
3. **Dodatkové tabulky**: „Mimo cyklisty“ (E13 s kolem) nebo značka jen pro motorová vozidla (B4, B5…)
   = cyklisty se netýká, `rejected`. Časové omezení, „průjezd na vlastní nebezpečí“, částečná
   uzavírka = zapiš jako `caution`, ne `closure`.
4. **Duplicita**: pokud stejný úsek už je v `closures/<route>.json` nebo `manual.json` (JSDI, OSM, ručně),
   použij `duplicate`. Víc hlášení od různých zařízení (`device`) z jednoho místa je silnější důkaz.
5. Když si nejsi jistý, nezapisuj a napiš Dominikovi s fotkou a odkazem na mapu.

## Zápis ověřené uzavírky do `closures/manual.json`
```json
{
  "id": "rider-<id hlášení>",
  "kind": "closure",
  "title": { "cs": "<obec>: <co je zavřené>", "en": "<town>: <what is closed>" },
  "from": "<datum hlášení>",
  "to": "<známý konec, jinak +30 dní>",
  "source": "rider report <id>",
  "geom": { "type": "LineString", "coordinates": [[lon, lat], …] }
}
```
`geom` = zavřený úsek po cestě `way` (geometrie z OSM, od značky k nejbližšímu dalšímu křížení,
pokud z fotky nebo okolí není vidět jinak). Pak hlášení označ `done … verdict=added`.

Fotky nikdy nezveřejňuj (můžou na nich být lidé a SPZ). Server je po 90 dnech maže sám.
