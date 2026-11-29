
## 1. Ziel und Geltungsbereich

Der Bot prüft die konfigurierte Coin-Liste stündlich, bewertet abgeschlossene Marktkerzen und führt nur dann Spot-Käufe aus, wenn Strategie, Datenqualität und Risikoprüfungen es zulassen. Diese Spec beschreibt den vorhandenen Programmablauf und die noch offenen Betriebsanforderungen.

- Unterstützt werden Binance-Spot-Paare mit USDC-Quote, Long-Einstiege und spätere Verkäufe; kein Hebel und kein Short.
- `paper` ist der Standard. `testnet` und `live` sind getrennte Betriebsmodi; Live-Handel ist ausdrücklich opt-in.
- RAG, News und KI-Agenten treffen keine Handelsentscheidung. Der Diagramm-Kasten „Trend 4h/1d, News“ bedeutet für Version 1 ausschließlich den 4h-Trend.
- Keine Kerze, kein sicherer Orderstatus oder kein belastbarer Risikowert bedeutet: keine neuen Käufe. Der Bot darf Schutz und Abgleich offener Positionen trotzdem weiterführen.
- Die Automatisierung deckt den normalen Ablauf ab. Bei nicht sicher lösbaren Exchange-, Daten- oder Zustellfehlern ist ein sicherer Stopp mit sichtbarem Fehler das vorgesehene Verhalten, keine autonome Erfolgsbehauptung.

## 2. Betriebsablauf

`HourlyTradingManager` startet mit dem Backend und plant den nächsten Lauf zur vollen Stunde plus 60 Sekunden. Ein Lock verhindert parallele Durchläufe. Ein Lauf gleicht zunächst Positionen ab, prüft danach Kontostand und Tagesrisiko, lädt die fest konfigurierte Coin-Liste, aktualisiert 1h-/4h-Kerzen, wertet die Strategie aus und plant beziehungsweise reserviert erlaubte Käufe.

Ein Fehler eines einzelnen Coins wird in dessen Ergebnis gespeichert, damit andere Coins weiter geprüft werden können. Fehler beim Abgleich offener Positionen oder bei der Risikoprüfung sperren dagegen neue Käufe. Telegram-Benachrichtigungen ergänzen den persistenten Lauf- und Entscheidungsstatus; sie ersetzen ihn nicht.

## 3. Strategie und Risikoregeln

Ein `BUY` erfordert alle folgenden Bedingungen auf geschlossenen Kerzen:

1. Schlusskurs 4h über EMA 200 (4h).
2. Bullischer MACD-Cross (12, 26, 9) auf 1h.
3. Schlusskurs 1h über EMA 20 (1h).
4. RSI 14 auf 1h zwischen 45 und 70.
5. Mindestens 500 Kerzen je Zeitrahmen sowie frische, vollständige Daten gemäß Kasten 4.

Sonst lautet die Entscheidung `NO_TRADE` mit Begründung. 1h-ATR 14 bestimmt den Stop-Abstand; es gibt keinen 1d- oder News-Filter.

| Regel | Standard | Wirkung |
| --- | ---: | --- |
| `RISK_PER_TRADE_PERCENT` | 0,5 % | Geplantes Risiko je Trade |
| `MAX_POSITION_PERCENT` | 20 % | Maximale Positionsgröße relativ zur Equity |
| `MAX_OPEN_POSITIONS` | 3 | Maximale Zahl offener Positionen |
| `COOLDOWN_HOURS` | 4 | Pause je Coin nach bekanntem Stop-Loss |
| `RISK_DAILY_LOSS_STOP_PERCENT` | 3 % | Käufe bis zum nächsten Risikotag sperren |
| `RISK_DAILY_PROFIT_STOP_PERCENT` | 6 % | Käufe bis zum nächsten Risikotag sperren |
| `RISK_USDC_STOP` | 25 USDC | Käufe unterhalb des USDC-Mindestbestands sperren |

Der Stop-Abstand beträgt `1,5 × ATR`; Werte unter 0,8 % oder über 5 % des Preises werden abgelehnt. Der Risikobetrag wird aus 0,5 % der Equity berechnet und auf 20 % der Equity sowie das freie USDC begrenzt. Das Ziel liegt bei 2R; Binance-Mindestnotional ist einzuhalten. Nach Füllung werden Stop und Ziel anhand des tatsächlichen Füllpreises berechnet.

Tagesgewinn und -verlust werden gegenüber der Tagesstart-Equity je Datum und Modus berechnet. Die Baseline wird aus der Kontoequity im Berliner Zeitfenster 00:00–00:05 angelegt; fehlt sie, bleiben neue Käufe gesperrt.

## 4. Modi und Ordervertrag

| Modus | Verhalten |
| --- | --- |
| `paper` | Live-Marktdaten, simulierte Orders und Positionen; Startkapital 1000 USDC, Gebühr 0,1 % und Slippage 0,05 % je Seite; keine Binance-Handelsorder |
| `testnet` | Binance-Testnet für Handelsorders; Kerzendaten können von der Live-API stammen; Testnet muss aktiviert sein |
| `live` | Reale Binance-Spot-Orders nur mit `TRADING_MODE=live`, `USE_TESTNET=false`, `TRADING_LIVE_CONFIRM=yes` und API-Schlüsseln |

Vor einem Kauf werden Signal und Position atomar als `PENDING` gespeichert. Der Broker sendet einen Market-Buy mit stabiler Client-Order-ID, prüft Fill-Menge/-Preis und Gebühren und platziert anschließend Stop-Loss und Take-Profit als OCO. Ein unklarer Orderausgang wird nicht blind erneut gesendet. Der Broker verwendet begrenzte Wiederholungen für Leseoperationen, nicht für unklare Schreiboperationen.

API-Schlüssel gehören nur in `.env`, ohne Auszahlungsrecht und möglichst mit IP-Beschränkung. Tests, die Orderverhalten prüfen, verwenden Fake-Exchanges und dürfen keine echten Orders senden.

## 5. Persistenz und Bedienoberfläche

SQLite speichert Läufe, Signale, finale Dispositionen, Orders, Positionen, Tagesstart-Equity und Benachrichtigungsstatus. Signale und Positionen sind nach Modus getrennt. Eindeutige Signal- und Positionsschlüssel sowie eine atomare Reservierung schützen vor Doppelausführungen.

Die Verantwortlichkeiten im aktuellen Code liegen bei `backend/config.py` (Konfiguration), `backend/api_only.py` (API und Scheduler-Start), `backend/hourly_trading_manager.py` (Laufsteuerung), `backend/trading/strategy.py` und `indicators.py` (Strategie), `planner.py` (Positionsplan), `broker.py` (Paper-/Binance-Ausführung) und `store.py` (SQLite). Das Risikomanagement wird über `backend/services/Start_signal.py` eingebunden.

Die Status- und Historienrouten stellen Laufstatus, Gründe und Positionen bereit:

- `GET /api/bot/status`
- `GET /api/bot/runs`
- `GET /api/positions`

Bestehende manuelle Start-/Stoppmöglichkeiten bleiben bestehen. Ein Stopp verhindert neue Käufe, beendet aber nicht den Abgleich oder die Betreuung offener Schutzorders.

## 6. Fehler- und Wiederanlaufregeln

| Fehler | Erforderliches Verhalten |
| --- | --- |
| Kerzenabruf fehlgeschlagen, unvollständig oder veraltet | Für den betroffenen Coin `NO_TRADE` speichern; Cache nicht als frisch ausgeben |
| Doppelte Kerze, Position oder paralleler Lauf | Keine zweite Order; bestehende Reservierung nachvollziehbar lassen |
| Binance-Leseoperation nicht erreichbar | Begrenzt erneut versuchen; danach Lauf/Position sichtbar als Fehler oder ungeklärt markieren |
| Orderantwort unklar | Zustand abgleichen, keine blinde Wiederholungsorder |
| Position nicht sicher abgeglichen oder geschützt | Käufe sperren, Fehler protokollieren und alarmieren |
| Tagesstart-Equity fehlt | Käufe sperren; aktuellen Kontostand nicht als Mitternachtswert ausgeben |
| Telegram-Zustellung fehlgeschlagen | Fehler im Laufstatus protokollieren; nicht als erfolgreich melden |

Ein `UNKNOWN`-Zustand erfordert Reconciliation. Falls Binance die tatsächliche Orderlage nicht zuverlässig bestätigt, muss der Bot stoppen und menschliche Klärung ermöglichen, statt Schutz oder Verkauf als erfolgreich vorzutäuschen.

## 7. Abnahme und Inbetriebnahme

Die fokussierten Regressionstests decken Strategie, Planner/Store, Paper- und Binance-Broker, Scheduler und API ab. Der zuletzt ausgeführte Satz umfasst 49 bestandene Tests und nutzt nur Fake-Exchange-Antworten.

Vor unbeaufsichtigtem Live-Betrieb sind zusätzlich erforderlich:

1. Paper-Betrieb über mindestens vier Wochen ohne ungeklärte Positionen und mit nachvollziehbaren Entscheidungen.
2. Testnet-Betrieb über mindestens zwei Wochen, einschließlich Fehler- und Wiederanlauffällen.
3. Prüfung eines mindestens zwölfmonatigen Backtests mit Gebühren, Slippage, maximalem Rückgang, Trade-Anzahl und BTC-Haltevergleich.
4. Manuelle Freigabe und Prüfung der Live-API-Berechtigungen; die Tests hier senden keine echten Binance-Orders.
5. Prüfung von Deployment, Hostzeit/NTP, Statusrouten und Telegram-Zustellung im Zielbetrieb.

## 8. Daten- und Ablaufvertrag je Diagramm-Kasten

Maßgeblich ist diese Spec, nicht jede Beschriftung des Diagramms: Der Diagramm-Kasten „Trend 4h/1d, News“ ist auf den 4h-Trend begrenzt. 1d- und News-Daten beeinflussen keine Kaufentscheidung. `HourlyTradingManager._run_broker_once()` ist der aktive Ablauf für `paper`, `testnet` und `live`. Live bleibt ausdrücklich opt-in; Standard ist Paper.

| Nr. / Kasten | Benötigte Daten und Quelle | Verbindliches Verhalten | Stand im Code |
| --- | --- | --- | --- |
| **1. Stundenlauf starten** | Berliner Lokalzeit; Prozess-/Threadzustand des `HourlyTradingManager` | Ein Lauf zur vollen Stunde plus 60 Sekunden. Läuft noch ein Durchgang, darf kein zweiter parallel starten. | **Erfüllt:** `start()` berechnet die nächste volle Stunde plus 60 Sekunden; `run_once()` schützt vor parallelen Läufen. Das konfigurierte `HOURLY_INTERVAL_SECONDS` steuert diesen festen Stundenplan nicht. |
| **2. Risiko-Stop prüfen** | Freies USDC und Kontowert vom Broker; Tagesstart-Equity pro Datum und Modus aus `day_start`; manueller Stopp aus `risk_state.json`; Grenzwerte aus `config.py`; Status offener Orders/Positionen | Zuerst offene Positionen abgleichen, danach Käufe sperren, wenn manueller Stopp aktiv ist, Tagesstart fehlt, eine Position ungeklärt/ungeschützt ist, das USDC-Minimum unterschritten oder Tagesgewinn/-verlust erreicht ist. Schutzorders und Abgleich laufen weiter. | **Teilweise erfüllt:** Limits, manueller Stopp und Sperre bei ungeklärten Positionen sind aktiv. Die Tagesstart-Equity wird nur beim Lauf zwischen 00:00 und 00:05 (Berlin) angelegt. Wird dieser Lauf verpasst, stoppt der Bot sicher, kann aber nicht selbstständig den exakten Kontowert um Mitternacht rekonstruieren. |
| **3. Coins auswählen** | `TRADE_COINS` aus der Anwendungskonfiguration; unterstützte Symbole aus `COINS`, Quote USDC | Version 1 handelt nur die konfigurierte Liste (Standard: BTCUSDC, ETHUSDC, SOLUSDC). Leere oder ungültige Auswahl erzeugt einen sichtbaren Fehler und keine Orders; keine dynamische Ersatzliste. | **Erfüllt:** nur `TRADE_COINS` wird genutzt; Werte werden normalisiert und dedupliziert. Leere/ungültige Auswahl stoppt den Lauf. |
| **4. Kerzen aktualisieren und filtern** | Binance-Kerzen für jedes ausgewählte Paar auf 1h und 4h; `close_time` und gültige `close`-Werte; für 1h zusätzlich `high`/`low` | Aktualisierung muss erfolgreich sein. Nur gültige, vollständig geschlossene, erwartete letzte Kerze je Zeitrahmen verwenden. Bei API-Fehler, fehlendem Zeitrahmen, offener/veralteter Kerze oder unvollständigen Werten `NO_TRADE` speichern; Cache-Daten nach fehlgeschlagenem Abruf nicht als frisch verwenden. | **Erfüllt mit Betriebsannahme:** der aktive Ablauf prüft Update-Erfolg, Kerzendaten und den erwarteten letzten 1h-/4h-Schlusszeitpunkt; Fehler führen zu `NO_TRADE`. Die Prüfung verwendet die lokale Systemzeit, daher muss der Host per NTP synchronisiert sein. |
| **5. Markt analysieren** | Mindestens 500 abgeschlossene 1h- und 500 abgeschlossene 4h-Kerzen je Coin. Strategie nutzt 1h-Schlusskurse sowie 1h-Hoch/Tief für ATR; 4h-Schlusskurse für den Trend. | Version-1-Kaufbedingungen: 4h-Schlusskurs über EMA 200; bullischer MACD-Cross (12, 26, 9) auf 1h; 1h-Schlusskurs über EMA 20; RSI 14 auf 1h zwischen 45 und 70. ATR 14 auf 1h liefert den Stop-Abstand. Kein 1d- oder News-Filter. | **Erfüllt:** `trading.strategy.evaluate()` und `trading.indicators` setzen diese Regeln um. Die Strategie prüft die Mindestanzahl, verlässt sich aber auf Kasten 4 für Aktualität und Kerzenschluss. |
| **6. Kaufentscheidung treffen und begründen** | Strategieergebnis; Symbol/Modus; Kerzenschlusszeit; Preis; ATR; Risiko-/Plan-Ablehnungs- oder Ausführungsgrund | `BUY` nur bei erfüllten Kriterien; andernfalls `NO_TRADE`. Strategieergebnis und endgültige Disposition einschließlich Risiko-/Plan-Ablehnung dauerhaft mit Grund und Modus speichern. | **Erfüllt:** `signals` enthält Strategie- und finale Aktion/Begründung. Schlüssel ist Modus + Symbol + Kerzenschlusszeit; Risiko- und Planner-Ablehnungen sowie Ausführungszustände werden finalisiert. |
| **7. Einstieg, Stop, Ziel und Größe berechnen** | `BUY`-Signal und ATR; Broker-Equity; freies USDC; Zahl offener Positionen; Konfiguration für Risiko, Positionsgröße und Binance-Mindestnotional | Stop-Abstand `1,5 × ATR`, nur bei 0,8–5 % des Signalpreises. Risiko-Betrag `0,5 %` der Equity, Positionswert höchstens 20 % der Equity und höchstens freies USDC; Mindestnotional beachten. Ziel bei 2R. Nach Ausführung Stop/Ziel anhand des tatsächlichen Füllpreises neu berechnen. | **Erfüllt:** `build_plan()` berechnet Grenzen und Größe; Broker berechnet Schutzpreise erneut anhand des Füllpreises. |
| **8. Limits, Doppelkäufe und Cooldown prüfen** | Offene Positionen je Modus/Symbol; letzte geschlossene Position samt Exit-Grund/-Zeit; Signal-Kerzenschlusszeit; `MAX_OPEN_POSITIONS`, `COOLDOWN_HOURS` | Nie mehr als drei offene Positionen insgesamt und höchstens eine je Coin/Modus. Signalreservierung atomar. Nach Stop-Loss gilt je Coin vier Stunden Cooldown. | **Erfüllt:** Datenbank-Unique-Index schützt offene Coin-Positionen; Reservierung verhindert parallele Doppelorders; Signale und Positionen sind pro Modus getrennt. Paper- und Binance-Positionen speichern den bekannten Exit-Grund und Cooldown wird geprüft. Unbekannter Exit-Grund löst vorsichtshalber keinen Stop-Loss-Cooldown aus. |
| **9. Market-Buy und OCO platzieren** | Freies USDC; gültiger Spot-Markt; eindeutige Client-Order-ID; Füllmenge, Füllpreis und Gebühren; Stop-/Zielpreise | Vor dem Kauf `PENDING` persistieren, Market-Buy senden, Füllung bestätigen und OCO schützen. Unklarer Ausgang nie blind wiederholen. **Live nur mit `TRADING_MODE=live`, `USE_TESTNET=false`, `TRADING_LIVE_CONFIRM=yes` und gültigen API-Schlüsseln.** | **Teilweise erfüllt:** Paper/Testnet und Live-Broker-Pfad sind implementiert. Default bleibt Paper; Live-Gates verhindern versehentliches Aktivieren. Tests nutzen ausschließlich Fake-Exchange. Bei unvollständiger/unklarer OCO-Antwort wird sicher gestoppt und reconciliert, eine vollständig automatische Not-Schließung ist noch nicht garantiert. Kein echter Live-Betrieb wurde verifiziert. |
| **10. Ergebnis mitteilen** | Ereignis/Entscheidung; Symbol, Order-/Positionsdaten, Preis, PnL oder Fehler; Telegram-Token und Chat-ID | Telegram-Meldung für Kauf, Verkauf, Tagesstopp, jeden Fehler und tägliche Zusammenfassung. Fehlende Zugangsdaten oder Zustellfehler dürfen nicht als erfolgreiche Meldung erscheinen; Fehler im Lauf protokollieren. | **Teilweise erfüllt:** Kauf, Verkauf, Tagesstopp, Fehler und Tageszusammenfassung werden gesendet; Telegram-Fehler landen im Lauf-Log. Ein `NO_TRADE` pro Coin wird nicht einzeln per Telegram gemeldet, sondern nur dauerhaft protokolliert. |

## 9. Offene Betriebsrisiken

Die folgenden Punkte bleiben offen; der Bot darf bei ihnen sicher stoppen statt mit unsicheren Annahmen weiterzuhandeln. Sie ändern nicht die Strategie und fügen keinen News-Filter hinzu.

1. **OCO-Recovery vervollständigen:** Fehlende Schutz-Legs anhand Binance-Orderdaten abgleichen und ungeschützte Mengen nach sicher bestätigter Cancel/Recovery schließen. Bei unklarem Ausgang Käufe sperren, alarmieren und keine Wiederholungsorder senden. Dieser Ausnahmefall braucht Testnet-Tests, bevor er unbeaufsichtigt genutzt wird.
2. **Tagesstart-Equity nach Ausfall:** Der Bot kann einen verpassten Mitternachtswert nicht exakt aus dem aktuellen Kontostand rekonstruieren. Bis eine unabhängige historische Equity-Quelle oder tägliche, überwachte Baseline existiert, bleibt der Handel bei fehlendem Tagesstart gesperrt.
3. **Live-Inbetriebnahme:** Erst nach Testnet-Laufzeit und manueller Prüfung API-Schlüssel mit Spot-Handelsrecht, ohne Auszahlungsrecht und möglichst mit IP-Beschränkung einsetzen. `TRADING_MODE=paper` bleibt Standard; Live-Orders wurden hier nicht an Binance gesendet.
4. **Benachrichtigungen/Deployment:** Telegram-Zustellfehler und API-Statusrouten im Zielbetrieb prüfen. Einzelne `NO_TRADE`-Meldungen sind nicht vorgesehen; Gründe stehen in Store/Laufhistorie. Hostzeit muss per NTP synchronisiert sein.

„100 % automatisiert“ gilt damit für den normalen, verifizierten Ablauf. Exchange-Ausfälle, unklare Orderausgänge und fehlende Risikobaselines müssen weiterhin sicher stoppen und alarmieren; sie dürfen nicht durch blindes Weiterhandeln kaschiert werden.

### Verifizierungsstand dieses Abgleichs

Die fokussierten Tests für Strategie, Planner/Store, Paper- und Binance-Broker, Scheduler und API bestanden: 49 Tests. Es wurden ausschließlich Fake-Exchange-Tests genutzt; keine echten Binance-Orders gesendet.
