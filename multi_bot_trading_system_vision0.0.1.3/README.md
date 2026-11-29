# Multi Bot Trading System
Trading System mit mehreren Trading-Bots und Signal-Aggregation

## Installation

Unter Windows PowerShell im Repository-Ordner:

```powershell
cd .\multi_bot_trading_system_vision0.0.1.3
python -m venv "$env:USERPROFILE\venvs\multi-bot"
& "$env:USERPROFILE\venvs\multi-bot\Scripts\python.exe" -m pip install --upgrade pip
& "$env:USERPROFILE\venvs\multi-bot\Scripts\python.exe" -m pip install -r requirements.txt
```

## Starten

Im Ordner `multi_bot_trading_system_vision0.0.1.3`:

```powershell
cd .\frontend\angular
npm install
npm run build
cd ..\..
& "$env:USERPROFILE\venvs\multi-bot\Scripts\python.exe" -m backend.api_only
```

Der Server liefert das Angular-Frontend aus `frontend/angular/dist/angular/browser` aus; ein Angular-Build ist erforderlich. Das Dashboard ist danach unter `http://127.0.0.1:5000` erreichbar. Die interaktive Swagger-Dokumentation mit „Try it out“ findest du unter `http://127.0.0.1:5000/docs`; das OpenAPI-Dokument liegt unter `http://127.0.0.1:5000/openapi.json`. Beim Laden eines Coins werden Marktdaten von Binance abgerufen; dafür ist eine Internetverbindung erforderlich.

### Start mit Docker Compose

Im Repository-Ordner mit `docker-compose.yml`:

```powershell
docker compose up --build -d
docker compose ps
```

Das Dashboard ist unter `http://127.0.0.1:4200` (Angular) und
`http://127.0.0.1:5000` (Flask) erreichbar. Beide Ports sind an localhost
gebunden; Angular leitet `/api`-Anfragen intern an den Backend-Service weiter.
Zum Beenden: `docker compose down`.

Trade- und Hourly-Endpunkte können Orders auslösen. Teste diese nur, wenn Testnet korrekt konfiguriert ist.

## Tests

Im selben Ordner:

```powershell
& "$env:USERPROFILE\venvs\multi-bot\Scripts\python.exe" -m pytest tests
```

## Konfiguration
Binance-Schlüssel werden sicher in einer `.env`-Datei im Projektordner eingetragen;
siehe [SETUP_GUIDE.md](./SETUP_GUIDE.md). Testnet ist standardmäßig aktiv. Für
Live-Kontostand und Live-Orders muss `TRADING_USE_TESTNET=false` ausdrücklich
gesetzt werden. Die API-Berechtigung für Auszahlungen darf nicht aktiviert sein.

Der neue Stundenbot läuft standardmäßig mit `TRADING_MODE=paper`. Der öffentliche
Kerzendaten-Refresh benötigt kein API-Token; geschützte POST-Routen verlangen
`X-API-Token` passend zu `TRADING_API_TOKEN`. Optionale
Telegram-Benachrichtigungen benötigen `TRADING_TELEGRAM_BOT_TOKEN` und
`TRADING_TELEGRAM_CHAT_ID`. Status und Verlauf stehen unter
`/api/bot/status`, `/api/bot/runs` und `/api/positions`.

Für Binance Testnet müssen `TRADING_MODE=testnet` und `TRADING_USE_TESTNET=true`
zusammenpassen. Live-Modus erfordert zusätzlich `TRADING_MODE=live`,
`TRADING_USE_TESTNET=false` und `TRADING_LIVE_CONFIRM=yes`; Tests verwenden
ausschließlich simulierte Exchange-Clients. Die Tages-Equity-Baseline wird
kurz nach Mitternacht (Berlin) gespeichert; fehlt sie, bleiben neue Käufe bis
zur nächsten Baseline gesperrt.

## Crypto Information Collector

Zusätzlich zum Trading-System gibt es einen separaten, modularen Crypto Information Collector. Er wird mit `python main.py` gestartet und liest die zentrale Konfiguration aus `config.json`.

Beispiel:

```bash
cd .\multi_bot_trading_system_vision0.0.1.3
.\venv\Scripts\python.exe main.py
```

Die Datei `config.json` steuert allgemeine Quellen, überwachte Personen und einzelne Coins. Ein Eintrag kann wie folgt hinzugefügt werden:

```json
{
  "general": {
    "sources": [
      {
        "name": "Binance",
        "type": "api",
        "url": "https://api.binance.com/api/v3/ticker/24hr",
        "enabled": true,
        "items": []
      }
    ]
  },
  "people_monitoring": [
    {
      "name": "Vitalik Buterin",
      "platform": "X",
      "username": "VitalikButerin",
      "topics": ["Ethereum", "Crypto"],
      "enabled": true,
      "posts": []
    }
  ],
  "coins": [
    {
      "name": "KITE",
      "symbol": "KITE",
      "sources": [
        {
          "name": "KITE News RSS",
          "type": "rss",
          "url": "https://example.com/kite-rss.xml",
          "enabled": true,
          "items": []
        }
      ],
      "news": []
    }
  ]
}
```

Für X-Posts müssen in einer lokalen `.env`-Datei zumindest `X_BEARER_TOKEN` oder `X_API_KEY` gesetzt werden. Wenn keine Berechtigungen existieren, meldet das Programm verständlich, dass das X-Modul nicht verfügbar ist.

## Features
- RSI, MACD, MFI Indikatoren
- Support/Resistance Erkennung
- Smart Money Concepts (Orderblocks, FVG)
- Harmonische Pattern
- Trendanalyse
- Signal-Aggregation mit Brain
- Binance Testnet für Ordertests