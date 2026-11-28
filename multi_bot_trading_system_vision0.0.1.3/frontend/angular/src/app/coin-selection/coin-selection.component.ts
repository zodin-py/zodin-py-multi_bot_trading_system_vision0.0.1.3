import { Component, OnDestroy, OnInit } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';

import { ApiService } from '../shared/services/api.service';
import { TradingChartComponent } from '../trading-chart/trading-chart.component';
import { AnalysisComponent } from '../analysis/analysis.component';
import {
  AnalysisSignal,
  AvailableCoin,
  CandleChartData,
  CoinSelectionResponse,
  IndicatorsResponse,
  RsiPoint,
  BacktestStrategy,
  BacktestResult,
  ReplayResponse,
  BacktestTrade,
  CandleData,
} from '../shared/models/api.models';

@Component({
  selector: 'app-coin-selection',
  standalone: true,
  imports: [CommonModule, FormsModule, TradingChartComponent, AnalysisComponent],
  templateUrl: './coin-selection.component.html',
  styleUrl: './coin-selection.component.css',
})
export class CoinSelectionComponent implements OnInit, OnDestroy {
  readonly timeframes = ['1m', '5m', '15m', '1h', '4h', '1d'];
  availableCoins: AvailableCoin[] = [];
  selectedCoin = '';
  selectedTimeframe = '5m';
  chartData: CandleChartData | null = null;
  analysisSignals: AnalysisSignal[] = [];
  loading = false;
  error: string | null = null;
  candlesLoaded = 0;
  newCandles = 0;
  rsiData: RsiPoint[] = [];
  rsiEnabled = false;
  private refreshTimer?: ReturnType<typeof setTimeout>;
  replayEnabled = false;
  replayPlaying = false;
  replayIndex = 0;
  replaySpeed = 1;
  private replayTimer?: ReturnType<typeof setInterval>;
  allCandles: CandleData[] = [];
  backtestStrategies: BacktestStrategy[] = [];
  selectedStrategy = '';
  initialCapital = 10000;
  commission = 0.001;
  strategyParams: Record<string, string | number | boolean> = {};
  backtestResult: BacktestResult | null = null;
  backtestRunning = false;
  private backtestTimer?: ReturnType<typeof setInterval>;
  manualPosition: {
    side: 'long' | 'short';
    entryPrice: number;
    size: number;
    stopLoss: number;
    takeProfit: number;
  } | null = null;
  manualSize = 1;
  manualStopLoss = 0;
  manualTakeProfit = 0;

  constructor(private readonly apiService: ApiService) {}

  ngOnInit(): void {
    this.loadAvailableCoins();
    this.loadBacktestCatalog();
  }

  loadBacktestCatalog(): void {
    this.apiService.getBacktestCatalog().subscribe({
      next: (response) => {
        this.backtestStrategies = response.strategies;
        if (this.backtestStrategies.length > 0) {
          this.selectStrategy(this.backtestStrategies[0].id);
        }
      },
      error: (err: unknown) => console.error('Failed to load backtest strategies', err),
    });
  }

  selectStrategy(strategyId: string): void {
    this.selectedStrategy = strategyId;
    const strategy = this.backtestStrategies.find((item) => item.id === strategyId);
    this.strategyParams = strategy ? { ...strategy.default_config } : {};
  }

  loadAvailableCoins(): void {
    this.apiService.getCoins().subscribe({
      next: (response) => {
        if (!response.success) {
          this.error = 'Die Coin-Liste konnte nicht geladen werden.';
          return;
        }

        this.availableCoins = response.coins.map((symbol) => ({
          value: symbol,
          label: symbol.replace(/USDT$/, ''),
        }));

        if (this.availableCoins.length > 0) {
          this.selectedCoin = this.availableCoins[0].value;
          this.loadCoinData(this.selectedCoin, this.selectedTimeframe);
        }
      },
      error: (err: unknown) => {
        console.error('Failed to load available coins', err);
        this.error = 'Die Coin-Liste konnte nicht geladen werden.';
      },
    });
  }

  loadCoinData(symbol: string, timeframe: string): void {
    if (!symbol) return;

    this.clearRefreshTimer();
    this.selectedCoin = symbol;
    this.selectedTimeframe = timeframe;
    this.loading = true;
    this.error = null;
    this.chartData = null;
    this.allCandles = [];
    this.analysisSignals = [];
    this.rsiData = [];
    this.candlesLoaded = 0;
    this.newCandles = 0;
    this.rsiData = [];

    this.refreshCandleData();
  }

  onCoinChange(symbol: string): void {
    this.loadCoinData(symbol, this.selectedTimeframe);
  }

  onTimeframeChange(timeframe: string): void {
    this.loadCoinData(this.selectedCoin, timeframe);
  }

  refreshCandleData(): void {
    if (!this.selectedCoin) return;

    this.clearRefreshTimer();
    this.loading = true;
    this.error = null;
    this.apiService
      .refreshCoinCandles(this.selectedCoin, this.selectedTimeframe)
      .subscribe({
        next: (response: CoinSelectionResponse) => {
          if (!response.success) {
            this.error = response.error || 'Kerzendaten konnten nicht aktualisiert werden.';
            this.loading = false;
            this.scheduleLiveRefresh();
            return;
          }

          this.candlesLoaded = response.candles_loaded;
          this.newCandles = response.new_candles;
          this.fetchCandleData();
        },
        error: (err: unknown) => {
          console.error('Failed to refresh candle data', err);
          this.error = 'Kerzendaten konnten nicht aktualisiert werden.';
          this.loading = false;
          this.scheduleLiveRefresh();
        },
      });
  }

  ngOnDestroy(): void {
    this.clearRefreshTimer();
    this.stopReplay();
    if (this.backtestTimer) clearInterval(this.backtestTimer);
  }

  private fetchCandleData(): void {
    this.apiService
      .getCoinCandles(this.selectedCoin, this.selectedTimeframe, 1000)
      .subscribe({
        next: (response: CandleChartData) => {
          if (!response.success) {
            this.error = response.error || 'Keine Kerzendaten verfügbar.';
            this.loading = false;
            this.scheduleLiveRefresh();
            return;
          }

          this.chartData = response;
          this.allCandles = response.candles;
          this.candlesLoaded = response.candle_count || response.candles.length;
          if (this.rsiEnabled) this.fetchRsiData();
          this.loading = false;
          this.scheduleLiveRefresh();
        },
        error: (err: unknown) => {
          console.error(
            `Failed to load candle data for ${this.selectedCoin}/${this.selectedTimeframe}`,
            err,
          );
          this.error = `Kerzendaten für ${this.selectedCoin} konnten nicht geladen werden.`;
          this.loading = false;
          this.scheduleLiveRefresh();
        },
      });
  }

  private scheduleLiveRefresh(): void {
    this.clearRefreshTimer();
    const intervalMilliseconds: Record<string, number> = {
      '1m': 60_000,
      '5m': 300_000,
      '15m': 900_000,
      '1h': 3_600_000,
      '4h': 14_400_000,
      '1d': 86_400_000,
    };
    const interval = intervalMilliseconds[this.selectedTimeframe] ?? 300_000;
    const delay = interval - (Date.now() % interval) + 1_500;
    this.refreshTimer = setTimeout(() => this.refreshCandleData(), delay);
  }

  private clearRefreshTimer(): void {
    if (this.refreshTimer !== undefined) {
      clearTimeout(this.refreshTimer);
      this.refreshTimer = undefined;
    }
  }

  private fetchRsiData(): void {
    if (!this.rsiEnabled) return;
    const symbol = this.selectedCoin.replace(/USDT$/, '');
    this.apiService.getIndicators(symbol, this.selectedTimeframe).subscribe({
      next: (response: IndicatorsResponse) => {
        if (
          response.symbol.replace('/', '') === this.selectedCoin.replace('/', '') &&
          response.timeframe === this.selectedTimeframe
        ) {
          this.rsiData = response.rsi_data ?? [];
        }
      },
      error: (err: unknown) => {
        console.error('Failed to load RSI history', err);
        this.rsiData = [];
      },
    });
  }

  onAnalysisSignalsChange(signals: AnalysisSignal[]): void {
    this.analysisSignals = signals;
  }

  onRsiSelectionChange(enabled: boolean): void {
    this.rsiEnabled = enabled;
    if (!enabled) {
      this.rsiData = [];
      return;
    }
    this.fetchRsiData();
  }

  openManualPosition(side: 'long' | 'short'): void {
    if (!this.allCandles.length) return;
    const candle = this.allCandles[this.replayIndex];
    if (!candle) return;
    this.manualPosition = {
      side,
      entryPrice: candle.close,
      size: this.manualSize,
      stopLoss: this.manualStopLoss,
      takeProfit: this.manualTakeProfit,
    };
  }

  closeManualPosition(): void {
    this.manualPosition = null;
  }

  getManualUnrealizedPnl(): number {
    if (!this.manualPosition || !this.allCandles.length) return 0;
    const candle = this.allCandles[this.replayIndex];
    if (!candle) return 0;
    const direction = this.manualPosition.side === 'long' ? 1 : -1;
    return (candle.close - this.manualPosition.entryPrice) * direction * this.manualPosition.size;
  }

  toggleReplay(): void {
    this.replayEnabled = !this.replayEnabled;
    if (!this.replayEnabled) {
      this.stopReplay();
      this.loadCoinData(this.selectedCoin, this.selectedTimeframe);
      return;
    }

    this.replayIndex = 0;
    this.replayPlaying = false;
    this.applyReplayCursor();
  }

  replayPrevious(): void {
    if (!this.chartData || this.replayIndex <= 0) return;
    this.replayIndex -= 1;
    this.applyReplayCursor();
  }

  replayNext(): void {
    if (this.replayIndex >= this.allCandles.length - 1) return;
    this.replayIndex += 1;
    this.applyReplayCursor();
  }

  replayStart(): void {
    this.replayIndex = 0;
    this.applyReplayCursor();
  }

  replayEnd(): void {
    if (!this.allCandles.length) return;
    this.replayIndex = this.allCandles.length - 1;
    this.applyReplayCursor();
  }

  toggleReplayPlayback(): void {
    if (this.replayPlaying) {
      this.stopReplay();
      return;
    }
    this.replayPlaying = true;
    const milliseconds = 1000 / this.replaySpeed;
    this.replayTimer = setInterval(() => {
      if (this.replayIndex >= this.allCandles.length - 1) {
        this.stopReplay();
        return;
      }
      this.replayIndex += 1;
      this.applyReplayCursor();
    }, milliseconds);
  }

  onReplaySpeedChange(speed: number): void {
    this.replaySpeed = speed;
    if (this.replayPlaying) {
      this.stopReplay();
      this.toggleReplayPlayback();
    }
  }

  stopReplay(): void {
    this.replayPlaying = false;
    if (this.replayTimer) {
      clearInterval(this.replayTimer);
      this.replayTimer = undefined;
    }
  }

  private applyReplayCursor(): void {
    if (!this.chartData || this.allCandles.length === 0) return;
    const boundedIndex = Math.max(0, Math.min(this.replayIndex, this.allCandles.length - 1));
    this.replayIndex = boundedIndex;
    const cursor = this.allCandles[boundedIndex].close_time;
    this.apiService.getReplay(this.selectedCoin, this.selectedTimeframe, cursor).subscribe({
      next: (response: ReplayResponse) => {
        if (!response.success) return;
        this.chartData = {
          ...this.chartData!,
          candles: response.candles,
          returned_count: response.candles.length,
          candle_count: response.candle_count,
        };
      },
      error: (err: unknown) => console.error('Replay cursor failed', err),
    });
  }

  runBacktest(): void {
    if (!this.selectedStrategy) return;
    this.backtestRunning = true;
    this.backtestResult = null;
    this.apiService.runBacktest({
      symbol: this.selectedCoin,
      timeframe: this.selectedTimeframe,
      strategy_id: this.selectedStrategy,
      initial_capital: this.initialCapital,
      commission: this.commission,
      strategy_params: this.strategyParams,
    }).subscribe({
      next: (response) => this.pollBacktest(response.backtest_id),
      error: (err: unknown) => {
        this.backtestRunning = false;
        const responseError = err as { error?: { error?: { message?: string } } };
        this.error = responseError.error?.error?.message || 'Backtest konnte nicht gestartet werden.';
      },
    });
  }

  private pollBacktest(backtestId: string): void {
    if (this.backtestTimer) clearInterval(this.backtestTimer);
    const fetchResult = () => {
      this.apiService.getBacktest(backtestId).subscribe({
        next: (result) => {
          this.backtestResult = result;
          if (result.status !== 'running') {
            this.backtestRunning = false;
            if (this.backtestTimer) clearInterval(this.backtestTimer);
          }
        },
        error: (err: unknown) => console.error('Backtest result failed', err),
      });
    };
    fetchResult();
    this.backtestTimer = setInterval(fetchResult, 500);
  }

  selectBacktestTrade(trade: BacktestTrade): void {
    if (!trade || !this.chartData) return;
    const entryIndex = this.allCandles.findIndex((candle) => candle.close_time >= trade.entry_time);
    if (entryIndex >= 0) this.replayIndex = entryIndex;
    this.applyReplayCursor();
  }
}
