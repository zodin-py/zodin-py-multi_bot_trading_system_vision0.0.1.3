import {
  AfterViewInit,
  ChangeDetectorRef,
  Component,
  ElementRef,
  Input,
  OnChanges,
  OnDestroy,
  SimpleChanges,
  ViewChild,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type ISeriesApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';

import { AnalysisSignal, CandleData } from '../shared/models/api.models';
import { ChartDrawingToolbarComponent } from '../chart-drawing-toolbar/chart-drawing-toolbar.component';
import {
  Divergence,
  DivergenceConfig,
  DivergenceSignal,
  calculateRsi,
  detectDivergences,
  DEFAULT_DIVERGENCE_CONFIG,
} from '../shared/utils/rsi-divergence';

// Marker plugin API wrapper (lightweight-charts typing limitation)
type MarkerPlugin = {
  setMarkers: (markers: SeriesMarker<Time>[]) => void;
  destroy: () => void;
};

@Component({
  selector: 'app-trading-chart',
  standalone: true,
  imports: [CommonModule, ChartDrawingToolbarComponent],
  templateUrl: './trading-chart.component.html',
  styleUrl: './trading-chart.component.css',
})
export class TradingChartComponent implements AfterViewInit, OnChanges, OnDestroy {
  @Input() candles: CandleData[] = [];
  @Input() analysisSignals: AnalysisSignal[] = [];
  @Input() symbol = '';
  @Input() timeframe = '';
  @Input() rsiEnabled = false;
  @Input() divergenceEnabled = false;
  @ViewChild('chartContainer', { static: true })
  private chartContainer!: ElementRef<HTMLDivElement>;

  constructor(private readonly changeDetector: ChangeDetectorRef) {}

  chartReady = false;
  autoScale = true;
  activeCandle: CandleData | null = null;
  selectedDivergence: DivergenceSignal | null = null;

  get chartApi(): IChartApi | null {
    return this.chart ?? null;
  }

  get chartSeries(): ISeriesApi<'Candlestick'> | null {
    return this.candleSeries ?? null;
  }

  // RSI / divergence state kept separate so they can be toggled independently of the backend source
  private _divergences: Divergence[] = [];

  get divergences(): Divergence[] {
    return this._divergences;
  }

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private chart?: IChartApi;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private markerPlugin?: any;
  private divergenceMarkerPlugin?: any;
  private candleSeries?: ISeriesApi<'Candlestick'>;
  private volumeSeries?: ISeriesApi<'Histogram'>;
  private rsiSeries?: ISeriesApi<'Line'>;
  private currentPriceLine?: ReturnType<ISeriesApi<'Candlestick'>['createPriceLine']>;
  private renderedCandles: CandleData[] = [];
  private renderedSymbol = '';
  private renderedTimeframe = '';
  private divergenceLines: Array<{
    id: string;
    rsiLine: ISeriesApi<'Line'>;
    priceLine: ISeriesApi<'Line'>;
  }> = [];
  private rsiThreshold70Line?: ReturnType<ISeriesApi<'Line'>['createPriceLine']>;
  private rsiThreshold30Line?: ReturnType<ISeriesApi<'Line'>['createPriceLine']>;
  private rsiThreshold50Line?: ReturnType<ISeriesApi<'Line'>['createPriceLine']>;
  private rsiThreshold40Line?: ReturnType<ISeriesApi<'Line'>['createPriceLine']>;
  private rsiThreshold60Line?: ReturnType<ISeriesApi<'Line'>['createPriceLine']>;

  ngAfterViewInit(): void {
    this.updateData();
    this.updateMarkers();
  }

  ngOnChanges(_changes: SimpleChanges): void {
    this.updateData();
    this.updateMarkers();
    this.syncPanes();
    this.updateRsiData();
  }

  ngOnDestroy(): void {
    this.cleanupChart();
    this.chart?.remove();
    this.chart = undefined;
  }

  zoomIn(): void {
    this.changeBarSpacing(1.25);
  }

  zoomOut(): void {
    this.changeBarSpacing(0.8);
  }

  goToLive(): void {
    this.chart?.timeScale().scrollToRealTime();
  }

  resetView(): void {
    this.autoScale = true;
    this.chart?.priceScale('right').applyOptions({ autoScale: true });
    this.chart?.timeScale().fitContent();
  }

  toggleAutoScale(): void {
    this.autoScale = !this.autoScale;
    this.chart?.priceScale('right').applyOptions({ autoScale: this.autoScale });
  }

  toggleRsi(): void {
    this.rsiEnabled = !this.rsiEnabled;
    this.syncPanes();
  }

  toggleDivergence(): void {
    this.divergenceEnabled = !this.divergenceEnabled;
    if (!this.divergenceEnabled) {
      this.clearDivergenceOverlay();
      return;
    }
    this.rebuildDivergenceOverlay();
  }

  selectDivergence(signal: DivergenceSignal): void {
    if (
      this.selectedDivergence?.timestamp === signal.timestamp &&
      this.selectedDivergence?.type === signal.type
    ) {
      this.selectedDivergence = null;
    } else {
      this.selectedDivergence = signal;
    }
    this.changeDetector.markForCheck();
  }

  deselectDivergence(): void {
    this.selectedDivergence = null;
    this.changeDetector.markForCheck();
  }

  handleDoubleClick(event: MouseEvent): void {
    const bounds = this.chartContainer.nativeElement.getBoundingClientRect();
    if (event.clientX >= bounds.right - 76) {
      this.autoScale = true;
      this.chart?.priceScale('right').applyOptions({ autoScale: true });
      return;
    }

    this.resetView();
  }

  /** Public helper used by tests for pure RSI computation (UI-free). */
  getTestRsi(): (number | null)[] {
    return this.calculateFrontendRsi(DEFAULT_DIVERGENCE_CONFIG.rsiPeriod);
  }

  /** Public helper used by tests to surface built divergences. */
  getTestDivergences(): Divergence[] {
    return this.divergences;
  }

  // ──────────────────────────────────────────────────────────────────────────
  // Chart creation
  // ──────────────────────────────────────────────────────────────────────────

  private createChart(): void {
    this.chart = createChart(this.chartContainer.nativeElement, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: '#0b1220' },
        textColor: '#94a3b8',
        fontFamily: 'Inter, Segoe UI, sans-serif',
        panes: {
          separatorColor: '#1e293b',
          separatorHoverColor: '#334155',
        },
      },
      grid: {
        vertLines: { color: 'rgba(51, 65, 85, 0.35)' },
        horzLines: { color: 'rgba(51, 65, 85, 0.35)' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: '#94a3b8', width: 1, style: 2, labelBackgroundColor: '#334155' },
        horzLine: { color: '#94a3b8', width: 1, style: 2, labelBackgroundColor: '#334155' },
      },
      rightPriceScale: {
        borderColor: '#334155',
        autoScale: true,
        scaleMargins: { top: 0.08, bottom: 0.25 },
      },
      timeScale: {
        borderColor: '#334155',
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 8,
        shiftVisibleRangeOnNewBar: false,
      },
      handleScroll: {
        mouseWheel: false,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: true,
      },
      handleScale: {
        mouseWheel: true,
        axisPressedMouseMove: { time: true, price: true },
        pinch: true,
      },
    });

    this.candleSeries = this.chart.addSeries(CandlestickSeries, {
      upColor: '#22c55e',
      downColor: '#ef4444',
      borderUpColor: '#22c55e',
      borderDownColor: '#ef4444',
      wickUpColor: '#22c55e',
      wickDownColor: '#ef4444',
      priceLineVisible: false,
      lastValueVisible: true,
    });

    this.volumeSeries = this.chart.addSeries(HistogramSeries, {
      priceScaleId: 'volume',
      priceFormat: { type: 'volume' },
      lastValueVisible: false,
      priceLineVisible: false,
    });
    this.markerPlugin = createSeriesMarkers(this.candleSeries!, []);
    this.divergenceMarkerPlugin = createSeriesMarkers(this.candleSeries!, []);
    this.chart.priceScale('volume')!.applyOptions({
      scaleMargins: { top: 0.82, bottom: 0 },
      visible: false,
    });

    this.syncPanes();

    this.chart.subscribeCrosshairMove((param) => {
      const candle = this.candleSeries ? param.seriesData.get(this.candleSeries) : undefined;
      if (
        candle &&
        'open' in candle &&
        'high' in candle &&
        'low' in candle &&
        'close' in candle
      ) {
        this.activeCandle =
          this.candles.find((item) => Math.floor(item.open_time / 1000) === Number(candle.time)) ??
          null;

        // Check if crosshair is near a divergence marker
        if (this.divergenceEnabled && this.divergences.length > 0) {
          const crosshairTime = Number(candle.time);
          const matchingDiv = this.findDivergenceAtTime(crosshairTime);
          if (matchingDiv) {
            this.selectedDivergence = this.buildDivergenceSignal(matchingDiv);
          } else {
            this.selectedDivergence = null;
          }
        }
      } else if (!param.time) {
        this.activeCandle = this.candles[this.candles.length - 1] ?? null;
        this.selectedDivergence = null;
      }
      this.changeDetector.markForCheck();
    });
    this.chartReady = true;
  }

  // ──────────────────────────────────────────────────────────────────────────
  // RSI pane & thresholds
  // ──────────────────────────────────────────────────────────────────────────

  private syncPanes(): void {
    if (!this.chart) return;

    if (!this.rsiEnabled) {
      if (this.rsiSeries) {
        this.chart.removeSeries(this.rsiSeries);
        this.rsiSeries = undefined;
      }
      this.removeThresholdLines();
      if (this.chart.panes().length > 1) this.chart.removePane(1);
      this.chart.panes()[0]?.setStretchFactor(1);
      this.clearDivergenceOverlay();
      return;
    }

    if (this.rsiSeries) return;

    const panes = this.chart.panes();
    panes[0]?.setStretchFactor(3);
    const rsiPane = this.chart.addPane(true);
    rsiPane.setStretchFactor(1);
    this.rsiSeries = this.chart.addSeries(LineSeries, {
      color: '#a855f7',
      lineWidth: 2,
      priceLineVisible: true,
      lastValueVisible: true,
      title: 'RSI 14',
      autoscaleInfoProvider: () => ({
        priceRange: { minValue: 0, maxValue: 100 },
      }),
    }, 1);
    this.chart.priceScale('right', 1).applyOptions({
      autoScale: false,
      scaleMargins: { top: 0.08, bottom: 0.08 },
    });

    // Helper lines at 30 / 70 (decent, dashed) and strategy thresholds at 40 / 60
    this.rsiThreshold70Line = this.rsiSeries.createPriceLine({
      price: 70, color: '#ef4444', lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: '',
    });
    this.rsiThreshold30Line = this.rsiSeries.createPriceLine({
      price: 30, color: '#22c55e', lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: '',
    });
    this.rsiThreshold50Line = this.rsiSeries.createPriceLine({
      price: 50, color: '#94a3b8', lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: '',
    });
    this.rsiThreshold40Line = this.rsiSeries.createPriceLine({
      price: 40, color: '#22c55e', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: '40',
    });
    this.rsiThreshold60Line = this.rsiSeries.createPriceLine({
      price: 60, color: '#ef4444', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: '60',
    });
    this.updateRsiData();
  }

  private removeThresholdLines(): void {
    if (!this.rsiSeries) return;
    if (this.rsiThreshold70Line) this.rsiSeries.removePriceLine(this.rsiThreshold70Line);
    if (this.rsiThreshold30Line) this.rsiSeries.removePriceLine(this.rsiThreshold30Line);
    if (this.rsiThreshold50Line) this.rsiSeries.removePriceLine(this.rsiThreshold50Line);
    if (this.rsiThreshold40Line) this.rsiSeries.removePriceLine(this.rsiThreshold40Line);
    if (this.rsiThreshold60Line) this.rsiSeries.removePriceLine(this.rsiThreshold60Line);
    this.rsiThreshold70Line = undefined;
    this.rsiThreshold30Line = undefined;
    this.rsiThreshold50Line = undefined;
    this.rsiThreshold40Line = undefined;
    this.rsiThreshold60Line = undefined;
  }

  // ──────────────────────────────────────────────────────────────────────────
  // RSI data (Spec 3 — frontend Wilder-RSI from candles, not backend series)
  // ──────────────────────────────────────────────────────────────────────────

  private updateRsiData(): void {
    if (!this.rsiEnabled || !this.rsiSeries) {
      this.rsiSeries?.setData([]);
      return;
    }
    const points = new Map<number, number>();
    const rsiValues = this.calculateFrontendRsi(DEFAULT_DIVERGENCE_CONFIG.rsiPeriod);
    for (let i = 0; i < rsiValues.length; i++) {
      const val = rsiValues[i];
      if (val === null || !Number.isFinite(val) || this.candles[i].open_time <= 0) continue;
      const timestamp = Math.floor(this.candles[i].open_time / 1000) as UTCTimestamp;
      points.set(timestamp, Math.max(0, Math.min(100, val)));
    }
    this.rsiSeries.setData(
      Array.from(points.entries())
        .sort(([left], [right]) => left - right)
        .map(([timestamp, value]) => ({ time: timestamp as UTCTimestamp, value })),
    );
    this.buildDivergences(DEFAULT_DIVERGENCE_CONFIG);
  }

  private calculateFrontendRsi(period: number): (number | null)[] {
    if (this.candles.length < 2) return [];
    const closes = this.candles.map((c) => c.close);
    return calculateRsi(closes, period);
  }

  // ──────────────────────────────────────────────────────────────────────────
  // Divergence detection & overlay (Spec 4 + 5)
  // ──────────────────────────────────────────────────────────────────────────

  private buildDivergences(config: DivergenceConfig): void {
    if (this.candles.length === 0) {
      this._divergences = [];
      this.clearDivergenceOverlay();
      return;
    }
    const rsi = this.calculateFrontendRsi(config.rsiPeriod);
    this._divergences = detectDivergences(this.candles, rsi, config);
    if (this.divergenceEnabled) {
      this.rebuildDivergenceOverlay();
    } else {
      this.clearDivergenceOverlay();
    }
  }

  private clearDivergenceOverlay(): void {
    for (const dl of this.divergenceLines) {
      dl.rsiLine.setData([]);
      dl.priceLine.setData([]);
      this.chart?.removeSeries(dl.rsiLine);
      this.chart?.removeSeries(dl.priceLine);
    }
    this.divergenceLines = [];
    if (this.divergenceMarkerPlugin) this.divergenceMarkerPlugin.setMarkers([]);
    this.selectedDivergence = null;
  }

  private rebuildDivergenceOverlay(): void {
    if (!this.rsiSeries || !this.divergenceMarkerPlugin) return;
    this.clearDivergenceOverlay();

    const markers: SeriesMarker<Time>[] = [];
    for (const div of this.divergences) {
      const bull = div.type === 'bullish';
      const rsiLineColor = bull ? '#22c55e' : '#ef4444';
      const priceLineColor = bull ? 'rgba(34,197,94,0.55)' : 'rgba(239,68,68,0.55)';
      const rsiLine = this.chart!.addSeries(LineSeries, {
        color: rsiLineColor,
        lineWidth: 1,
        lineStyle: 1,
        crosshairMarkerRadius: 0,
        lastValueVisible: false,
        priceLineVisible: false,
      }, 1);
      const priceLine = this.chart!.addSeries(LineSeries, {
        color: priceLineColor,
        lineWidth: 1,
        lineStyle: 1,
        crosshairMarkerRadius: 0,
        lastValueVisible: false,
        priceLineVisible: false,
      });
      rsiLine.setData([
        {
          time: Math.floor(this.candles[div.p1.index].open_time / 1000) as UTCTimestamp,
          value: div.p1.rsi,
        },
        {
          time: Math.floor(this.candles[div.p2.index].open_time / 1000) as UTCTimestamp,
          value: div.p2.rsi,
        },
      ]);
      const p1Time = Math.floor(this.candles[div.p1.index].open_time / 1000) as UTCTimestamp;
      const p2Time = Math.floor(this.candles[div.p2.index].open_time / 1000) as UTCTimestamp;
      priceLine.setData([
        { time: p1Time, value: div.p1.price },
        { time: p2Time, value: div.p2.price },
      ]);
      this.divergenceLines.push({ id: `${div.type}-${div.p1.index}`, rsiLine, priceLine });

      const confirmedCandleIdx = Math.min(div.confirmedAtIndex, this.candles.length - 1);
      const candle = this.candles[confirmedCandleIdx];
      if (!candle) continue;
      const direction: 'aboveBar' | 'belowBar' = bull ? 'belowBar' : 'aboveBar';
      const text = bull ? 'Bull Div' : 'Bear Div';
      markers.push({
        time: Math.floor(candle.open_time / 1000) as UTCTimestamp,
        position: direction,
        color: bull ? '#22c55e' : '#ef4444',
        shape: bull ? 'arrowUp' : 'arrowDown',
        text,
      });
    }
    this.divergenceMarkerPlugin.setMarkers(markers);
  }

  // ──────────────────────────────────────────────────────────────────────────
  // Candle / volume updates
  // ──────────────────────────────────────────────────────────────────────────

  private updateData(): void {
    if (!this.chart && this.candles.length > 0) this.createChart();
    if (!this.chart || !this.candleSeries || !this.volumeSeries) return;

    const contextChanged =
      this.renderedSymbol !== this.symbol || this.renderedTimeframe !== this.timeframe;
    if (contextChanged || this.renderedCandles.length === 0) {
      this.setAllData();
      this.chart.timeScale().fitContent();
      this.chart.timeScale().scrollToRealTime();
      return;
    }

    const newestRendered = this.renderedCandles[this.renderedCandles.length - 1];
    const newCandles = this.candles.filter((candle) => candle.open_time > newestRendered.open_time);
    if (newCandles.length === 0) return;

    const visibleRange = this.chart.timeScale().getVisibleLogicalRange();
    const wasFollowingLive = this.isAtLiveEdge(visibleRange);
    for (const candle of newCandles) {
      this.candleSeries.update(this.toCandlePoint(candle));
      this.volumeSeries.update(this.toVolumePoint(candle));
    }

    const totalLength = this.renderedCandles.length + newCandles.length;
    if (totalLength > 1000) {
      this.setAllData();
      if (visibleRange) {
        const offset = this.renderedCandles.length - totalLength;
        this.restoreVisibleRange(visibleRange, wasFollowingLive, offset);
      }
    } else {
      this.renderedCandles = [...this.renderedCandles, ...newCandles];
      this.updatePriceLine();
      if (visibleRange) this.restoreVisibleRange(visibleRange, wasFollowingLive, 0);
      this.updateRsiData();
    }
    this.activeCandle = this.candles[this.candles.length - 1] ?? null;
  }

  private setAllData(): void {
    this.renderedCandles = this.candles.slice(-1000);
    this.renderedSymbol = this.symbol;
    this.renderedTimeframe = this.timeframe;
    this.candleSeries?.setData(
      this.renderedCandles.map((candle) => this.toCandlePoint(candle)),
    );
    this.volumeSeries?.setData(
      this.renderedCandles.map((candle) => this.toVolumePoint(candle)),
    );
    this.activeCandle = this.renderedCandles[this.renderedCandles.length - 1] ?? null;
    this.updatePriceLine();
    this.updateRsiData();
  }

  private updatePriceLine(): void {
    if (!this.candleSeries || this.renderedCandles.length === 0) return;
    if (this.currentPriceLine) this.candleSeries.removePriceLine(this.currentPriceLine);

    const lastCandle = this.renderedCandles[this.renderedCandles.length - 1];
    const bullish = lastCandle.close >= lastCandle.open;
    this.currentPriceLine = this.candleSeries.createPriceLine({
      price: lastCandle.close,
      color: bullish ? '#22c55e' : '#ef4444',
      lineWidth: 1,
      lineStyle: 2,
      axisLabelVisible: true,
      title: 'Last',
    });
  }

  private updateMarkers(): void {
    if (!this.markerPlugin) return;

    const markers: SeriesMarker<Time>[] = [];
    for (const signal of this.analysisSignals) {
      const candle = this.candles.find((item) => item.close_time === signal.timestamp);
      if (!candle) continue;

      const bullish = signal.direction === 'bullish';
      const bearish = signal.direction === 'bearish';
      markers.push({
        time: Math.floor(candle.open_time / 1000) as UTCTimestamp,
        position: bullish ? 'belowBar' : bearish ? 'aboveBar' : undefined as unknown as 'aboveBar',
        color: bullish
          ? '#22c55e'
          : bearish
            ? '#ef4444'
            : '#a78bfa',
        shape: bullish ? 'arrowUp' : bearish ? 'arrowDown' : 'circle',
        text: signal.title,
      });
    }

    this.markerPlugin.setMarkers(markers);
  }

  // ──────────────────────────────────────────────────────────────────────────
  // Helpers
  // ──────────────────────────────────────────────────────────────────────────

  private changeBarSpacing(factor: number): void {
    const timeScale = this.chart?.timeScale();
    if (!timeScale) return;
    const currentSpacing = timeScale.options().barSpacing;
    timeScale.applyOptions({ barSpacing: Math.max(2, Math.min(40, currentSpacing * factor)) });
  }

  private isAtLiveEdge(range: { to: number } | null): boolean {
    return range !== null && range.to >= this.renderedCandles.length - 2;
  }

  private restoreVisibleRange(
    range: { to: number; from: number },
    wasFollowingLive: boolean,
    offset: number,
  ): void {
    if (wasFollowingLive) {
      this.chart?.timeScale().scrollToRealTime();
      return;
    }
    this.chart?.timeScale().setVisibleLogicalRange({
      from: range.from + offset,
      to: range.to + offset,
    });
  }

  private toCandlePoint(candle: CandleData) {
    return {
      time: Math.floor(candle.open_time / 1000) as UTCTimestamp,
      open: candle.open,
      high: candle.high,
      low: candle.low,
      close: candle.close,
    };
  }

  private toVolumePoint(candle: CandleData) {
    return {
      time: Math.floor(candle.open_time / 1000) as UTCTimestamp,
      value: candle.volume,
      color: candle.close >= candle.open
        ? 'rgba(34, 197, 94, 0.35)'
        : 'rgba(239, 68, 68, 0.35)',
    };
  }

  private findDivergenceAtTime(crosshairTime: number): Divergence | null {
    return (
      this.divergences.find((div) => {
        const candle = this.candles[div.confirmedAtIndex];
        return candle && Math.floor(candle.open_time / 1000) === crosshairTime;
      }) ?? null
    );
  }

  private buildDivergenceSignal(div: Divergence): DivergenceSignal {
    const bull = div.type === 'bullish';
    const confirmedIdx = Math.min(div.confirmedAtIndex, this.candles.length - 1);
    const candle = this.candles[confirmedIdx];
    return {
      type: div.type,
      timestamp: candle.open_time,
      candle_index: confirmedIdx,
      price: candle.close,
      title: bull ? 'Bullish Regular Divergence' : 'Bearish Regular Divergence',
      description: `${div.type === 'bullish' ? 'Lower Low' : 'Higher High'} price, ${bull ? 'Higher Low' : 'Lower High'} RSI · ${div.barsBetween} bars · RSI: ${div.p1.rsi.toFixed(1)} → ${div.p2.rsi.toFixed(1)}`,
    };
  }

  private cleanupChart(): void {
    if (!this.chart) return;
    this.clearDivergenceOverlay();
    if (this.rsiSeries) {
      this.chart.removeSeries(this.rsiSeries);
      this.rsiSeries = undefined;
    }
    this.markerPlugin?.destroy();
    this.divergenceMarkerPlugin?.destroy();
    this.markerPlugin = undefined;
    this.divergenceMarkerPlugin = undefined;
  }
}