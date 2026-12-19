# 6. Ograniczenia

## Strategia i wyniki

- **Strategia bazowa nie jest opłacalna po kosztach.** Backtest od 2024-08-01 pokazuje wynik ujemny głównie z powodu prowizji i whipsaw – serii małych strat w konsolidacji. Trafność jest zbliżona do progu opłacalności (~33% przy stosunku zysku do ryzyka 2:1), więc koszty przesądzają o wyniku. Strategia ma za to wyraźnie mniejsze obsunięcie kapitału niż buy & hold na ETH i SOL. Celem projektu jest infrastruktura danych i ocena wkładu agenta, a nie zyskowna strategia.
- **Brak podziału in-sample / out-of-sample.** Parametry strategii i progi reżimu nie były optymalizowane, ale też nie walidowano ich na odłożonym okresie.
- **Krótka historia paper tradingu.** Wnioski o wkładzie agenta wymagają wielu tygodni działania; agent jest wywoływany tylko wtedy, gdy strategia proponuje wejście, więc liczba obserwacji rośnie powoli. Po 11 dniach każde konto miało tylko 9 transakcji, a różnicę wyników przesądziła jedna z nich (patrz [07_wyniki.md](07_wyniki.md)).
- **Paper trading upraszcza wykonanie.** Brak częściowych realizacji, kolejki zleceń i wpływu na rynek; poślizg i prowizja są stałe.

## Dane

- **Opóźnienie o jeden cykl.** Transformacja pomija zapisy z ostatniej minuty (`SAFETY_LAG`), więc świeże dane trafiają do silver w następnym cyklu. Po dłuższej przerwie pierwszy cykl kończy się niezaliczonym testem świeżości – kolejny już przechodzi.
- **Historia open interest tylko ok. 29 dni.** Binance udostępnia historię OI wyłącznie z ostatniego miesiąca; przerwa w działaniu systemu dłuższa niż ~29 dni oznacza trwałą lukę w OI.
- **Dane makro przybliżone co do terminu publikacji.** `publication_lag_days` to ostrożne szacunki (np. M2 – 45 dni), a nie kalendarz publikacji; system nie korzysta z historycznych wersji serii (vintages, parametry `realtime_start` / ALFRED), więc backtest widzi wartości po rewizjach.
- **Jedno źródło danych rynkowych.** Awaria lub zmiana API Binance zatrzymuje potok; nie ma źródła zapasowego.
- **Pobieranie REST co minutę zamiast WebSocketów.** Wystarcza dla decyzji na 1h, ale nie nadaje się do strategii reagujących w sekundach.
- **Ograniczenia licencyjne.** Serii NASDAQCOM i VIXCLS nie wolno redystrybuować – dane nie mogą trafić do publicznego repozytorium ani publicznego dashboardu.

## Agent LLM

- **Model lokalny jest słabszy od dużych modeli komercyjnych** i działa na CPU wolno. Na serwerze (`qwen3:4b`, 2 vCPU) pierwsza odpowiedź trwała ok. 4,5 minuty przy limicie `timeout_seconds = 300`, czyli z niewielkim zapasem; w tym czasie łańcuch świec czeka, a pominięte cykle nadrabia następny. Przekroczenie limitu kończy się bezpiecznym odrzuceniem propozycji. W 11 dniach działania najdłuższa udana odpowiedź trwała 295 s, a jedno wywołanie (14.12) przekroczyło limit – zapas praktycznie zniknął, więc przy dłuższej pracy należy skrócić kontekst, zwiększyć `timeout_seconds` albo użyć mocniejszej maszyny.
- **Uzasadnienia modelu bywają wewnętrznie sprzeczne.** Przykład z pierwszej decyzji na serwerze: „EMA gap widening (negative values becoming less negative)” – wartości „mniej ujemne” oznaczają zwężanie się różnicy, nie rozszerzanie. Uzasadnienie służy do audytu decyzji, a nie jako wiarygodne wyjaśnienie przyczyn.
- **Wynik agenta nie jest deterministyczny między wersjami modelu.** Temperatura 0 ogranicza losowość, ale aktualizacja modelu w Ollamie może zmienić decyzje – dlatego zapisywany jest model i skrót promptu.
- **Prompt opiera się na heurystykach** (progi funding, RSI, dystans od EMA) sformułowanych ekspercko, a nie wyuczonych z danych.
- **Błędy w porównywaniu liczb.** W pierwszych 12 wywołaniach na serwerze (8–11.12.2026, `qwen3:4b`, prompt `decision_v1`) agent 7 razy odrzucił propozycję, z czego 2 odrzucenia są sprzeczne z regułą, na którą sam się powołał: „`dist_ema_200_pct = 6.49 < 1.5%`” (8.12, ETHUSDT) i „`3.09 < 1.5%`” (11.12, ETHUSDT). Według promptu odległość ponad 3% od EMA 200 przemawia za zatwierdzeniem. Pierwsze z tych odrzuceń opóźniło wejście o godzinę i pogorszyło cenę wejścia. Model językowy nie wykonuje niezawodnie nawet prostych porównań liczbowych.
- **Luka w prompcie `decision_v1`.** Prompt określa zatwierdzenie dla |dist| > 3% i odrzucenie dla |dist| < 1,5%, ale nie mówi, co zrobić w przedziale 1,5–3%. Agent traktuje ten przedział jak odrzucenie (np. 2,33%, 2,64%, 2,78%), a w uzasadnieniach powołuje się raz na próg 1,5%, raz na 3%. Prompt świadomie nie jest zmieniany w trakcie zbierania wyników, żeby porównanie kont `baseline` i `agent` dotyczyło jednej wersji agenta.
- **Odrzucenie opóźnia wejście, a nie je anuluje.** Po odrzuceniu konto pozostaje bez pozycji, a strategia ponawia propozycję przy każdej kolejnej świecy 1h, dopóki sygnał trwa. Wpływ agenta to więc głównie przesunięcie momentu wejścia (np. ETHUSDT 11.12: sześć odrzuceń z rzędu, wejście 6 h później), a nie rezygnacja z transakcji. Wnioski o wkładzie agenta trzeba interpretować w tym świetle.
- **Możliwy kierunek zmian (wariant v2).** Progi liczbowe (dystans od EMA 200, percentyl zmienności, funding) liczy kod i przekazuje modelowi jako gotowe flagi; model ocenia tylko to, czego nie da się prosto policzyć. To eliminuje błędy porównań i lukę w regułach.

## Infrastruktura

- **Jeden serwer, brak redundancji.** Awaria maszyny zatrzymuje system; dane odtwarzają się z API dzięki watermarkom (z wyjątkiem OI starszego niż ~29 dni i decyzji paper tradingu z czasu przerwy).
- **Brak automatycznych kopii zapasowych bazy.** Historię paper tradingu i wywołań agenta należy archiwizować ręcznie (`pg_dump`).
- **Brak alertów.** O błędach informuje dashboard i logi; nie ma powiadomień e-mail / komunikator.
- **Ograniczony czas działania serwera.** Plan AWS Free kończy się po 6 miesiącach lub po wyczerpaniu kredytów (200 USD, przy ok. 2,65 USD/dzień wystarcza na ok. 75 dni pracy ciągłej). Po zakończeniu planu zasoby są zatrzymywane, a konto zamykane, więc przed końcem trzeba wykonać kopię bazy (`pg_dump`) i pobrać ją na komputer operatora.
- **Dostęp SSH ograniczony do jednego adresu IP.** Zmiana domowego adresu IP operatora wymaga aktualizacji reguły w grupie zabezpieczeń EC2.
- **Kill switch wymaga ręcznego odblokowania** – świadomie, ale konto pozostaje zatrzymane do interwencji operatora.

## Możliwe kierunki rozwoju

- **Agent v2:** progi liczbowe (dystans od EMA 200, percentyl zmienności, funding) liczone w kodzie i przekazywane modelowi jako gotowe flagi; uzupełnienie luki 1,5–3% w regułach; krótszy kontekst, żeby odpowiedź mieściła się z zapasem w limicie czasu.
- **Wiarygodna ocena wkładu agenta:** dłuższy okres paper tradingu albo odtworzenie (replay) decyzji agenta na historycznych sygnałach z backtestu – kontekst budowany jest bez look-ahead, więc setki decyzji można ocenić bez czekania tygodniami.
- **Strategia:** warianty z podziałem in-sample / out-of-sample; filtr ograniczający liczbę transakcji w konsolidacji, bo koszty obrotu przesądzają o wyniku.
- **Operacje:** automatyczne kopie zapasowe bazy (`pg_dump` według harmonogramu do magazynu obiektowego), alerty e-mail lub komunikator o błędach potoku i zadziałaniu kill switcha, ciągła integracja (testy przy każdym pushu).
- **Dane:** źródło zapasowe dla danych rynkowych; dodatkowe dane specyficzne dla krypto (likwidacje, przepływy na giełdy); WebSockety zamiast pobierania REST co minutę przy strategiach o krótszym horyzoncie.
- **Skala:** zmiany przy stukrotnie większym wolumenie opisuje [02_perspektywy.md](02_perspektywy.md) (sekcja 2.3).
