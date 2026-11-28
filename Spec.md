RSI Divergence Spec · MD
Feature Specification: RSI & Regular Divergence im bestehenden Chart
1. Ziel

Im bestehenden Chart (trading-chart.component, lightweight-charts v5) soll ein RSI(14) in einem eigenen Pane unterhalb des Preis-Charts angezeigt werden. Darauf aufbauend werden Regular Divergences automatisch erkannt und sowohl im Preis-Pane als auch im RSI-Pane visualisiert.

WICHTIG:

Der bestehende Chart, die Drawing-Toolbar, Zoom/Scroll, Candle-Updates und Datenfluss dürfen nicht kaputtgehen.
Keine zweite Chart-Instanz. Keine neue Chart-Library.
Keine unnötigen Refaktorierungen. Zuerst die bestehende Architektur analysieren (trading-chart.component.ts, chart-drawing-toolbar, coin-selection, api.models.ts).
2. Regeln der Divergence (verbindlich)

Basis: RSI(14) nach Wilder, Source = Close.

Bullish Regular Divergence

Preis macht ein tieferes Tief (Lower Low).
RSI macht ein höheres Tief (Higher Low).
Das erste (ältere) RSI-Tief liegt unter 40.

Bearish Regular Divergence

Preis macht ein höheres Hoch (Higher High).
RSI macht ein tieferes Hoch (Lower High).
Das erste (ältere) RSI-Hoch liegt über 60.

Abstand: Die beiden Pivot-Punkte liegen mindestens 5 und höchstens 60 Kerzen auseinander (inklusive Grenzen).

Nur Regular Divergence. Keine Hidden Divergence.

3. RSI-Berechnung
Wilder-RSI: RMA-Glättung (alpha = 1/14), Seed = einfacher Durchschnitt der ersten 14 Änderungen. Muss mit TradingView ta.rsi(close, 14) übereinstimmen.
Achtung: backend/services/indicators_service.py nutzt aktuell rolling().mean() (Cutler-RSI, NICHT Wilder). Diese Funktion nicht wiederverwenden und das bestehende Indikator-Panel (/api/indicators) nicht ändern.
Berechnung im Frontend (TypeScript) direkt aus den Candles, die der Chart bereits hat (CandleData[], max. 1000 Stück). Kein neuer Backend-Endpoint nötig.
Reine, getrennt testbare Funktionen in eigener Datei, z. B. src/app/shared/utils/rsi-divergence.ts:
calculateRsi(closes: number[], period = 14): (number | null)[]
findPivots(values: number[], left: number, right: number, type: 'low' | 'high'): number[]
detectDivergences(candles, rsi, config): Divergence[]
4. Pivot- und Erkennungslogik

Pivot-Definition (Default, konfigurierbar):

Ein RSI-Pivot-Low bei Index i, wenn rsi[i] strikt kleiner ist als die left Werte davor und die right Werte danach. Pivot-High analog.
Default left = 3, right = 3.
Pivots werden auf dem RSI bestimmt. Der zugehörige Preis ist low (bei Bullish) bzw. high (bei Bearish) derselben Kerze.

Paarbildung:

Für jeden bestätigten Pivot (neuer, zweiter Punkt) wird der unmittelbar vorherige Pivot gleichen Typs als erster Punkt verwendet.
Abstand p2 - p1 muss zwischen 5 und 60 liegen. Liegt der vorherige Pivot außerhalb, gibt es für diesen Pivot keine Divergence (kein Zurückspringen auf noch ältere Pivots).
Bullish: low[p2] < low[p1] UND rsi[p2] > rsi[p1] UND rsi[p1] < 40.
Bearish: high[p2] > high[p1] UND rsi[p2] < rsi[p1] UND rsi[p1] > 60.

Repaint-Freiheit:

Ein Pivot gilt erst nach right weiteren Kerzen als bestätigt. Die Divergence wird dem Bestätigungszeitpunkt (Index p2 + right) zugeordnet, nicht rückwirkend p2.
Es werden nur geschlossene Kerzen verwendet (der Candle-Speicher enthält ohnehin nur geschlossene Kerzen).
Bei Kerzen-Updates darf sich eine bereits angezeigte Divergence nicht ändern oder verschwinden.
5. Darstellung

RSI-Pane

Zweites Pane im bestehenden Chart (lightweight-charts v5 Panes, addSeries(LineSeries, options, paneIndex = 1)).
RSI-Linie, Hilfslinien bei 30 / 50 / 70 sowie die Strategie-Schwellen 40 und 60 (dezent, gestrichelt), Skala 0–100.
Pane-Höhe ca. 25–30 % der Gesamthöhe, Dark-Theme passend zum bestehenden Chart.
Das Volumen-Histogramm und die Candle-Serie bleiben unverändert.

Divergence-Visualisierung

Linie im RSI-Pane zwischen den beiden RSI-Pivots.
Linie im Preis-Pane zwischen den beiden Pivot-Kerzen (Low-zu-Low bzw. High-zu-High).
Farben: Bullish grün, Bearish rot (passend zu den vorhandenen Candle-Farben #22c55e / #ef4444).
Marker an der Bestätigungskerze (Pfeil + Label „Bull Div" / „Bear Div") via lightweight-charts Marker-Plugin.
Tooltip/Info: bei Hover oder im OHLC-Header-Bereich Typ, Abstand in Kerzen, RSI-Werte beider Punkte.

Interaktion

Toggle-Button in chart-actions (neben Auto Scale / Reset View): „RSI" zum Ein-/Ausblenden des RSI-Panes und „Div" zum Ein-/Ausblenden der Divergences.
Zoom und Scroll müssen RSI-Pane und Preis-Pane synchron halten (gemeinsame Zeitachse, ist bei Panes im selben Chart bereits gegeben).
Die bestehende Drawing-Toolbar (Canvas-Overlay) darf nicht verschoben oder verdeckt werden. Prüfen, dass die Koordinatenberechnung des Overlays (chartElement.clientHeight, timeScale().width()) mit mehreren Panes weiterhin korrekt arbeitet und Zeichnungen nur im Preis-Pane liegen.
6. Konfiguration

Zentrale Konstante/Interface, keine Magic Numbers im Code:

ts
export interface DivergenceConfig {
  rsiPeriod: 14;          // fix
  bullishMaxFirstRsi: 40;
  bearishMinFirstRsi: 60;
  minBarsBetween: 5;
  maxBarsBetween: 60;
  pivotLeft: 3;
  pivotRight: 3;
}

Werte aus Abschnitt 2 sind Defaults und müssen unverändert bleiben. Pivot-Parameter sind die einzigen frei wählbaren Werte.

7. Technische Anforderungen
Angular-Standalone-Stil und Code-Konventionen des Projekts beibehalten (Prettier: singleQuote, printWidth: 100).
Logik (RSI, Pivots, Divergence) komplett UI-frei und rein funktional.
Chart-Anbindung in trading-chart.component oder in einer eigenen kleinen Komponente/Service, die an die vorhandene IChartApi andockt. Keine bestehenden Methoden umschreiben, nur erweitern.
Neuberechnung bei: neuem Symbol/Timeframe (setAllData) und bei neuen Kerzen (update-Pfad). Beim Kontextwechsel alte Serien/Linien/Marker sauber entfernen (kein Memory Leak, ngOnDestroy beachten).
Performance: Berechnung über maximal 1000 Kerzen ist O(n); kein Neuberechnen bei jedem Crosshair-Event.
Keine neuen npm-Abhängigkeiten.
8. Tests (Vitest)

Unit-Tests für die reine Logik, ohne Chart:

calculateRsi: Vergleich mit bekannten TradingView-Referenzwerten (Fixture mit mind. 50 Closes), erste 14 Werte null.
findPivots: einfache Reihen mit bekannten Hoch-/Tiefpunkten, Randfälle am Anfang/Ende.
detectDivergences:
Bullish-Fixture wird erkannt.
Bearish-Fixture wird erkannt.
Erster RSI-Pivot genau bei 40 bzw. 60 → keine Divergence (strikt unter/über).
Abstand 4 und 61 → keine Divergence; Abstand 5 und 60 → Divergence.
Preis macht kein Lower Low → keine Bullish-Divergence.
Repaint-Test: Ergebnis für candles[0..n] ist Teilmenge/identisch zum Ergebnis für candles[0..n+k] (bereits erkannte Divergences bleiben).
Bestehende Tests (app.spec.ts, coin-selection.component.spec.ts) müssen weiter grün sein.
9. Akzeptanzkriterien
[ ] „RSI Divergence" erscheint unter „Strategien"; Auswahl aktiviert die Chart-Divergenzen ohne Backend-Analyzer.
[ ] RSI(14) (Wilder) wird in eigenem Pane unter dem Chart angezeigt und stimmt mit TradingView überein.
[ ] Bullish/Bearish Regular Divergences werden gemäß Abschnitt 2 und 4 korrekt erkannt.
[ ] Linien im Preis- und RSI-Pane sowie Marker werden korrekt gezeichnet und bleiben bei Zoom/Scroll an den richtigen Kerzen.
[ ] Bereits angezeigte Divergences ändern sich bei neuen Kerzen nicht (kein Repaint).
[ ] RSI-/Divergence-Toggle funktioniert, Wechsel von Symbol/Timeframe räumt alles sauber auf.
[ ] Drawing-Toolbar, Zoom, Auto Scale, Reset View, Go to Live funktionieren unverändert.
[ ] Unit-Tests aus Abschnitt 8 vorhanden und grün; ng build ohne Fehler.
10. Priorität / Reihenfolge
Reine Logik + Unit-Tests (RSI, Pivots, Divergence).
RSI-Pane mit Hilfslinien.
Divergence-Linien und Marker.
Toggles, Tooltip, Cleanup, Prüfung der Drawing-Toolbar-Kompatibilität.
11. Out of Scope
Hidden Divergence, andere Oszillatoren (MACD etc.).
Backend-/API-Änderungen, Alerts, Benachrichtigungen.
Automatisches Trading oder Einbindung in Brain/Executor.
Backtesting/Statistik der Signale.
Speicherung der Divergences (werden bei jedem Laden neu berechnet).
12. Abschließende Anweisung

Analysiere zuerst die bestehende Chart-Architektur und passe die Umsetzung daran an. Ändere keine funktionierenden Chart-Funktionen und führe keine unnötige Refaktorierung durch. Wenn etwas in diesem Spec mit dem vorhandenen Code kollidiert (z. B. Pane-Handling in lightweight-charts v5 vs. Canvas-Overlay), melde es und wähle die kleinste sichere Lösung.