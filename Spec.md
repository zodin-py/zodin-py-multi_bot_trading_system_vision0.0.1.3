# Spec: Stündlicher Trading-Bot

Nov 29, 2026 · @Zo\_din

## 1. Ziel und Regeln

Der Bot prüft jede Stunde ausgewählte Coins, entscheidet nach festen Regeln und handelt nur, wenn alle Risikoprüfungen bestehen. Grundlage ist dein Repository, Stand Commit 425d80c.

**Im Umfang:** Binance Spot, nur Kaufen und später Verkaufen (kein Short, kein Hebel), Paare mit USDC.

**Nicht im Umfang (Version 1):** News-Bewertung, RAG-Chat und KI-Agenten treffen keine Handelsentscheidung.

Feste Regeln für den ganzen Code:

1. `TRADING_MODE` ist `paper`, `testnet` oder `live`. Standard ist `paper`.
2. Entschieden wird nur mit abgeschlossenen Kerzen.
3. Im Zweifel nicht handeln: fehlende oder alte Daten ergeben `NO_TRADE`.
4. Keine Position ohne Stop-Loss.
5. Jede Entscheidung wird mit Grund gespeichert.

## 2. Ablauf eines Stundenlaufs

&#91;embedded content: Ablauf eines Stundenlaufs\]

Pro Stunde läuft höchstens ein Durchgang. Ein Fehler bei einem Coin stoppt die anderen nicht. Schlägt der Abgleich oder die Risikoprüfung fehl, wird nichts gekauft.

## 3. Zuerst reparieren

Diese Fehler kommen vor jeder neuen Funktion, weil alles andere darauf aufbaut.

| Nr. | Datei | Änderung | Fertig, wenn |
| --- | --- | --- | --- |
| F1 | `hourly_trading_manager.py` | Richtung aus `direction` lesen, nicht aus `type` | RSI überkauft zählt als bearish |
| F2 | `hourly_trading_manager.py` | `update_candle_data()` vor `load_candles()` | Letzte 1h-Kerze ist die gerade geschlossene |
| F3 | `hourly_trading_manager.py`, `start()` | Lauf zur vollen Stunde + 60 s statt `wait(3600)` nach Programmstart | Start um 10:17 führt zum Lauf um 11:01 |
| F4 | `trade_history_service.py` | `set_sandbox_mode(False)` entfernen, `USE_TESTNET` nutzen | Wallet und Historie nutzen dieselbe Umgebung |
| F5 | `api_only.py` | Auf `127.0.0.1` hören; alle POST-Routen verlangen Header `X-API-Token` | Anfrage ohne Token ergibt 401 |
| F6 | `trade_execution_service.py` | Verkaufsmenge = gefüllte Menge minus Gebühr in diesem Coin, dann abrunden | OCO klappt auch, wenn die Gebühr im Coin bezahlt wird |

F1 ist nur eine Zwischenlösung. Die Strategie aus Abschnitt 4 ersetzt das Zählen.

## 4. Strategie, Handelsplan und Risiko

Die folgende Strategie ist ein Startvorschlag zum Testen. Sie ist nicht geprüft und verspricht keinen Gewinn.

**Coins:** neue Einstellung `TRADE_COINS = BTCUSDC, ETHUSDC, SOLUSDC`. Analyse und Order nutzen dasselbe Paar. `today-coins.json` wird in Version 1 nicht gebraucht.

**BUY nur, wenn alle Bedingungen gelten** (letzte geschlossene Kerze):

1. Trend: Schlusskurs 4h liegt über der EMA 200 (4h).
2. Auslöser: MACD (12, 26, 9) auf 1h kreuzt die Signallinie nach oben.
3. Bestätigung: Schlusskurs 1h liegt über der EMA 20 (1h).
4. Nicht überhitzt: RSI 14 (1h) liegt zwischen 45 und 70.
5. Daten: mindestens 500 Kerzen je Zeitrahmen.

Sonst ist das Ergebnis `NO_TRADE` mit der ersten nicht erfüllten Bedingung als Grund.

**Handelsplan**

- Stop-Abstand = 1,5 × ATR 14 (1h). Liegt er unter 0,8 % oder über 5 % des Preises: kein Trade.
- Stop-Loss = Kaufpreis − Stop-Abstand. Take-Profit = Kaufpreis + 2 × Stop-Abstand.
- Beide Preise werden aus dem tatsächlichen Füllpreis berechnet.
- Betrag = (Kontowert × 0,5 %) ÷ Stop-Abstand in %, höchstens 20 % des Kontowerts und höchstens das freie USDC.
- Liegt der Betrag unter der Mindestorder von Binance: kein Trade.

Beispiel: Konto 1000 USDC, Stop-Abstand 2 %. Das Risiko von 5 USDC ergäbe 250 USDC. Die Grenze von 20 % kürzt auf 200 USDC, der Verlust am Stop ist dann etwa 4 USDC plus Gebühren.

**Limits** (alle in `config.py`)

| Einstellung | Wert | Wirkung |
| --- | --- | --- |
| `RISK_PER_TRADE_PERCENT` | 0,5 | Geplanter Verlust je Trade |
| `MAX_POSITION_PERCENT` | 20 | Größte Position |
| `MAX_OPEN_POSITIONS` | 3 | Gleichzeitig offen, eine je Coin |
| `COOLDOWN_HOURS` | 4 | Pause je Coin nach einem Stop-Loss |
| `RISK_DAILY_LOSS_STOP_PERCENT` | 3 | Keine Käufe mehr bis morgen (vorhanden) |
| `RISK_DAILY_PROFIT_STOP_PERCENT` | 6 | Keine Käufe mehr bis morgen (vorhanden) |
| `RISK_USDC_STOP` | 25 | Keine Käufe bei zu wenig Guthaben (vorhanden) |

Neu: Tagesgewinn und Tagesverlust werden gegen den Kontowert um 00:00 Uhr (Berlin) gerechnet, inklusive offener Positionen. `RISK_USDC_STOP` prüft nur USDC, nicht USDT.

## 5. Module und Datenbank

Neuer Code kommt nach `backend/trading/`; vorhandene Dienste werden weiterverwendet.

| Modul | Aufgabe | Nutzt |
| --- | --- | --- |
| `models.py` | Datenklassen |  |
| `indicators.py` | EMA, MACD, RSI, ATR als reine Funktionen | Wilder-RSI aus `rsi.py` |
| `strategy.py` | `evaluate()`, ohne Netz und ohne Dateien | `indicators.py` |
| `planner.py` | Stop, Ziel, Betrag, Limits | `models.py` |
| `store.py` | SQLite lesen und schreiben | `data/bot.db` |
| `broker.py` | `PaperBroker` und `BinanceBroker` mit gleicher Schnittstelle | `TradeExecutionService` |
| `reconciler.py` | Offene Positionen abgleichen | `broker`, `store` |
| `notifier.py` | Telegram-Nachrichten |  |
| `hourly_trading_manager.py` | Nur noch Reihenfolge steuern | alle oben, `RiskManager` |

**Schnittstellen**

```python
@dataclass(frozen=True)
class Signal:
    symbol: str
    action: Literal["BUY", "NO_TRADE"]
    reason: str
    candle_close_time: int   # ms
    price: float
    atr: float | None

@dataclass(frozen=True)
class TradePlan:
    symbol: str
    quote_amount: float      # USDC
    stop_distance: float
    reward_ratio: float = 2.0

def evaluate(symbol, candles_1h, candles_4h) -> Signal: ...
def build_plan(signal, equity, free_usdc, open_positions) -> TradePlan | Rejection: ...

class Broker(Protocol):
    def equity(self) -> float: ...
    def free_usdc(self) -> float: ...
    def open_position(self, plan: TradePlan, client_order_id: str) -> Position: ...
    def sync_position(self, position: Position) -> Position: ...
```

**Datenbank (SQLite)**

| Tabelle | Felder | Eindeutig |
| --- | --- | --- |
| `runs` | id, started\_at, finished\_at, status, equity, error | id |
| `signals` | id, run\_id, symbol, candle\_close\_time, action, reason, price, atr | symbol + candle\_close\_time |
| `orders` | id, position\_id, client\_order\_id, binance\_id, type, status, qty, price, fee, created\_at | client\_order\_id |
| `positions` | id, signal\_id, symbol, mode, state, qty, entry\_price, stop\_price, target\_price, exit\_price, pnl, opened\_at, closed\_at | signal\_id |
| `day_start` | date, mode, equity | date + mode |

Zustände einer Position: `PENDING`, `OPEN`, `PROTECTED`, `CLOSED`, `UNKNOWN`, `FAILED`.

## 6. Orders, Fehlerfälle, Sicherheit

**Reihenfolge beim Kauf**

1. Position als `PENDING` mit eigener `client_order_id` speichern, bevor etwas gesendet wird.
2. Market-Buy mit USDC-Betrag senden, dabei dieselbe ID mitgeben.
3. Füllmenge, Füllpreis und Gebühr speichern: `OPEN`.
4. Stop und Ziel berechnen, OCO setzen: `PROTECTED`.

`TradeExecutionService.execute()` verlangt heute Stop und Ziel schon vor dem Kauf. Er wird in zwei Methoden geteilt: `buy()` und `protect()`. Der Stop ist ein Market-Stop (`sl_limit` leer), damit er bei schnellem Fall eher ausgeführt wird.

| Fehlerfall | Verhalten |
| --- | --- |
| Keine Antwort nach dem Kauf | `UNKNOWN`; per `client_order_id` nachfragen, nie blind neu senden |
| OCO schlägt fehl | Sofort verkaufen (vorhanden), melden |
| Notverkauf schlägt fehl | Bot stoppt (`manual_stop`), dringende Meldung |
| Neustart | Zuerst alle nicht geschlossenen Positionen abgleichen |
| Binance nicht erreichbar | 3 Versuche mit Wartezeit nur beim Lesen, dann Lauf als `ERROR` |
| Kerze fehlt oder ist alt | Coin überspringen, Grund speichern |
| Zweiter Lauf zur selben Kerze | Eindeutiger Eintrag in `signals` verhindert Doppelkauf |

**Modi**

- `paper`: Live-Marktdaten, keine Orders. Startkapital 1000 USDC, Gebühr 0,1 % und Slippage 0,05 % je Seite. Treffen Stop und Ziel dieselbe Kerze, zählt der Stop.
- `testnet`: echte Order-Aufrufe ohne echtes Geld. Die Kerzen kommen heute immer von der Live-API, die Testnet-Preise können abweichen.
- `live`: nur mit `TRADING_MODE=live` und zusätzlich `TRADING_LIVE_CONFIRM=yes`. `USE_TESTNET` muss zum Modus passen, sonst Abbruch beim Start.

**Sicherheit:** API-Schlüssel nur in `.env`, ohne Auszahlungsrecht, mit IP-Beschränkung. Keine Schlüssel in Logs.

**Benachrichtigung:** Kauf, Verkauf mit Ergebnis, Tagesstopp, jeder Fehler und einmal täglich eine Zusammenfassung.

**Neue API-Routen**

| Route | Liefert |
| --- | --- |
| `GET /api/bot/status` | Modus, letzter Lauf, nächster Lauf, Stoppgrund |
| `GET /api/bot/runs` | Letzte Läufe mit Signalen und Gründen |
| `GET /api/positions` | Offene und geschlossene Positionen |

Vorhandene Routen für manuellen Stopp und Start bleiben. Ein Stopp verhindert Käufe; Abgleich und OCOs laufen weiter.

## 7. Umsetzung und Tests

Arbeite die Schritte in dieser Reihenfolge ab; der nächste beginnt erst, wenn die Abnahme erfüllt ist.

- [ ] **Schritt 1: Reparaturen F1 bis F6.** Abnahme: je Fehler ein Test, alle grün.
- [ ] **Schritt 2: `indicators.py` und `strategy.py`.** Abnahme: Tests für BUY und jeden `NO_TRADE`-Grund mit festen Kerzendaten.
- [ ] **Schritt 3: Backtest mit derselben `evaluate()`-Funktion.** Nur Long, mit Gebühren und Slippage, mindestens 12 Monate Daten. Dafür muss das Laden über 1000 Kerzen hinaus möglich werden. Abnahme: Bericht mit Ergebnis, größtem Rückgang, Anzahl Trades und Vergleich mit BTC halten.
- [ ] **Schritt 4: `planner.py` und `store.py`.** Abnahme: Beispiel aus Abschnitt 4 ergibt 200 USDC; Limits sind getestet.
- [ ] **Schritt 5: `PaperBroker` und neuer Stundenlauf.** Abnahme: 4 Wochen Betrieb ohne ungeklärte Fehler, jede Entscheidung nachvollziehbar.
- [ ] **Schritt 6: Benachrichtigung und Status-Routen.** Abnahme: Testfehler erzeugt eine Telegram-Nachricht.
- [ ] **Schritt 7: `BinanceBroker` im Testnet.** Abnahme: alle Fälle aus der Fehlertabelle mit simulierten Antworten getestet, mindestens 2 Wochen Testnet.
- [ ] **Schritt 8: Live nur nach eigener Entscheidung.** Voraussetzung: Backtest und Paper-Ergebnis nach Kosten sind für dich vertretbar. Mit kleinem Betrag beginnen.

Tests, die Orders senden könnten, nutzen immer einen nachgebauten Broker, nie echte Schlüssel.
