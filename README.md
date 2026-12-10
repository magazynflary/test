# Strona testowa Magazynu Flary: piaskownica zasiewana z magazynflary/prod

To repozytorium buduje stronę testową (https://magazynflary.github.io/test/)
z kodu jednej gałęzi repozytorium
[`magazynflary/prod`](https://github.com/magazynflary/prod) i z własnych
treści testowych. Kod strony tu nie mieszka i nikt go tu nie przenosi:
zmiany kodu idą gałęzią i pull requestem do `magazynflary/prod`.

W repozytorium są tylko:

- `content-test/`, `assets-test/` - kopia wzorcowych treści testowych z
  `magazynflary/prod` (fikcyjne artykuły, autorzy, wydania i strony); to tu
  zapisuje CMS strony testowej (piaskownica);
- `source-ref` - jedna linia: nazwa gałęzi `magazynflary/prod`, którą
  testujemy;
- `.seeded-from` - co i skąd skopiowano ostatnio (pisze go skrypt);
- `.github/workflows/build.yml` i `tools/seed.py` (z testami w `tests/`) -
  zasiewanie i budowanie;
- `.github/workflows/ci-notifications.yml` - powiadomienia o pushach w Talku.

Przy każdym pushu na `master` (także publikacji w CMS-ie) i przy ręcznym
uruchomieniu workflow najpierw zasiewa piaskownicę, jeśli trzeba, potem
pobiera kod `magazynflary/prod` z tej samej gałęzi, podstawia treści
testowe z tego repozytorium i buduje stronę akcją budowania z
`magazynflary/prod` (`.github/actions/site-build`, ta sama co dla
produkcji), zawsze w środowisku Hugo `test`. Strona nie ma harmonogramu:
odtwarzacze nagrań odświeżają się przy następnym przebiegu.

## Jak przetestować gałąź

Zmień jedną linię w `source-ref` na nazwę gałęzi `magazynflary/prod` i zrób
commit na `master` (przez stronę GitHuba albo git). Historia tego pliku to
dziennik, co kiedy było testowane. Powrót: wpisz z powrotem `master`.
Po scaleniu testowanej gałęzi od razu wpisz z powrotem `master`. Inaczej
piaskownica dalej buduje stary kod tej gałęzi, bez żadnego błędu. Jeśli
gałąź zostanie potem usunięta, każdy przebieg kończy się odmową przy
zasiewaniu: strona zostaje w ostatniej wersji, publikacje z CMS-a się na
niej nie pojawiają, a Talk dostaje powiadomienie o błędzie.

Testowana gałąź musi zawierać `master` `magazynflary/prod` z 2026-12-10 lub
późniejszy (scal do niej `master` albo przenieś ją na niego - rebase).
Gałąź starsza nie ma `content-test/` i `assets-test/` ani wspólnej akcji
budowania (`.github/actions/site-build`): przebieg kończy się wtedy już przy
zasiewaniu błędem wewnętrznym („Internal error: … pathspec 'content-test'
did not match any files”), a nie komunikatem „No shared build action”;
nic nie zostaje zacommitowane i strona zostaje w ostatniej wersji.
Komunikat „No shared build action” dostaje gałąź, która ma treści testowe,
ale nie ma akcji budowania. Szkic CMS-a (`cms/*`) otwarty przed 2026-12-10
kończy się tym samym błędem wewnętrznym. Szkice i tak sprawdza się w
podglądzie nadchodzącego wydania, nie tutaj, a gałęzi CMS-a nigdy się nie
przenosi (rebase).

Zmiana nazwy gałęzi zawsze kopiuje treści testowe z nowej gałęzi, więc
treści pasują do testowanego kodu.

## Kiedy treści testowe się odświeżają

- inna gałąź w `source-ref`: zawsze. To odrzuca wpisy zapisane w testowym
  CMS-ie (zostają w historii, jak przy ręcznym odświeżeniu); przejście na
  gałąź i powrót na `master` odrzuca je przy obu zmianach;
- ta sama gałąź, wzorce w `magazynflary/prod` się zmieniły, piaskownica
  nietknięta od ostatniego zasiewu: same;
- ta sama gałąź, wzorce się zmieniły, ale w piaskownicy ktoś coś zmienił:
  nie; w podsumowaniu przebiegu jest uwaga „Sandbox not refreshed”;
- ręcznie: Actions → „Seed and build the test site” → Run workflow →
  zaznacz „refresh”. To odrzuca zmiany w piaskownicy.

Szkic z CMS otwarty przed odświeżeniem po publikacji przywraca swoją wersję
całego pliku, także to, co odświeżenie w nim zmieniło. Jeśli szkic i
odświeżenie zmieniły te same linie, CMS nie ostrzega: zapisuje plik ze szkicu
(commit „Force merge of: …”).

## Jak odzyskać odrzucone zmiany

Odświeżenie to zwykły commit „Seed from <gałąź>@<sha>”; poprzednie treści
zostają w historii. Żeby je przywrócić:

```sh
git revert <sha commitu „Seed from …”>
git push
```

Wpis, który ma zostać na stałe (wszędzie, także w podglądach gałęzi i
lokalnie), trzeba przenieść pull requestem do `content-test/` w
`magazynflary/prod`.

## Bezpieczeństwo

- Zasiewanie (jedyne zadanie z prawem zapisu) uruchamia tylko
  `tools/seed.py` z tego repozytorium. `magazynflary/prod` jest pobierane do
  tymczasowego repozytorium i czytane gitem; z gałęzi nic się nie wykonuje.
- Kopiowane są wyłącznie pliki z `content-test/` i `assets-test/`: bez
  dowiązań symbolicznych, submodułów i plików `.git*` (poza `.gitkeep`),
  najwyżej 5000 plików i 100 MB. Do budowania idą tylko zwykłe pliki.
- `source-ref` musi być nazwą gałęzi `magazynflary/prod` - nie sha, nie tag,
  nie inne repozytorium.
- Budowanie (kod gałęzi) działa bez prawa zapisu do repozytorium, z
  uprawnieniami tylko do publikacji na Pages.
- Commit zasiewu (token przebiegu) nie uruchamia nowego przebiegu: zasiew i
  budowanie dzieją się w jednym.

## Znane ograniczenia

- **Token CMS-a może zmienić workflow.** `tools/seed.py` i
  `.github/workflows/` leżą na `master`, do którego pisze testowy CMS swoim
  tokenem. Zmieniony `seed.py` działa w zadaniu zasiewu i może podać
  dowolny `source-sha`; zadanie budowania uruchomi wtedy ten kod z
  uprawnieniami `pages: write` i `id-token: write`. Prawo zapisu do
  repozytorium nie rośnie: token już je ma. Dwa sposoby zamknięcia na
  później (niezbudowane): chronić `tools/` i `.github/` zestawem reguł
  (ruleset) albo sprawdzać w zadaniu budowania, że `source-sha` to głowa
  gałęzi z `source-ref`.
- **Co może kod gałęzi w zadaniu budowania.** Może opublikować cokolwiek na
  Pages tego repozytorium, uzyskać tokeny OIDC repozytorium i czytać jego
  zmienne. Jego JavaScript jest serwowany z tej samej domeny co testowy
  CMS (https://magazynflary.github.io/test/), więc może odczytać token CMS-a,
  który przeglądarka trzyma w localStorage po zalogowaniu. Produkcja
  (magazynflary.pl) ma własną domenę.
- **Gałąź bez `content-test/` lub `assets-test/`** (sprzed `master` z
  2026-12-10) kończy przebieg błędem wewnętrznym `tools/seed.py` przy
  zasiewaniu (exit 7), nie czytelnym komunikatem; nic nie jest
  commitowane, strona zostaje w ostatniej wersji.
- **Wersja Hugo** pochodzi z pierwszej linii `hugo-version:` w
  `.github/workflows/deploy.yml` testowanej gałęzi, czytanej według reguł
  serwera podglądów (`flary-preview-build.py`, `parse_hugo_version`). Jedna
  różnica: serwer nie czyta pliku workflow dłuższego niż 20000 bajtów,
  a ten workflow czyta jego pierwsze 20000 znaków.

Testy: `python3 -m unittest discover -s tests`.
