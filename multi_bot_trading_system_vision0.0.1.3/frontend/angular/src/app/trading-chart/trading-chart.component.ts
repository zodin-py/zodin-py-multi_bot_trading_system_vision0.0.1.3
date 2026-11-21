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
  type ISeriesMarkersPluginApi,
  type ISeriesApi,
  type LogicalRange,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';

import { AnalysisSignal, CandleData, RsiPoint } from '../shared/models/api.models';
import { ChartDrawingToolbarComponent } from '../chart-drawing-toolbar/chart-drawing-toolbar.component';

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
  @Input() rsiData: RsiPoint[] = [];
  @Input() rsiEnabled = false;
  @ViewChild('chartContainer', { static: true })
  private chartContainer!: ElementRef<HTMLDivElement>;

  constructor(private readonly changeDetector: ChangeDetectorRef) {}

  chartReady = false;
  autoScale = true;
  activeCandle: CandleData | null = null;

  private chart?: IChartApi;
  private candleSeries?: ISeriesApi<'Candlestick'>;
  private volumeSeries?: ISeriesApi<'Histogram'>;
  private rsiSeries?: ISeriesApi<'Line'>;
  private markerPlugin?: ISeriesMarkersPluginApi<Time>;
  private currentPriceLine?: ReturnType<ISeriesApi<'Candlestick'>['createPriceLine']>;
  private renderedCandles: CandleData[] = [];
  private renderedSymbol = '';
  private renderedTimeframe = '';

  get chartApi(): IChartApi | null {
    return this.chart ?? null;
  }

  get chartSeries(): ISeriesApi<'Candlestick'> | null {
    return this.candleSeries ?? null;
  }

  ngAfterViewInit(): void {
    this.updateData();
    this.updateMarkers();
  }

  ngOnChanges(_changes: SimpleChanges): void {
    this.updateData();
    this.updateMarkers();
    this.syncRsiPane();
    this.updateRsiData();
  }

  ngOnDestroy(): void {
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

  handleDoubleClick(event: MouseEvent): void {
    const bounds = this.chartContainer.nativeElement.getBoundingClientRect();
    if (event.clientX >= bounds.right - 76) {
      this.autoScale = true;
      this.chart?.priceScale('right').applyOptions({ autoScale: true });
      return;
    }

    this.resetView();
  }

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
    this.markerPlugin = createSeriesMarkers(this.candleSeries, []);
    this.chart.priceScale('volume').applyOptions({
      scaleMargins: { top: 0.82, bottom: 0 },
      visible: false,
    });

    this.syncRsiPane();

    this.chart.subscribeCrosshairMove((param) => {
      const candle = this.candleSeries ? param.seriesData.get(this.candleSeries) : undefined;
      if (candle && 'open' in candle && 'high' in candle && 'low' in candle && 'close' in candle) {
        this.activeCandle =
          this.candles.find((item) => Math.floor(item.open_time / 1000) === Number(candle.time)) ??
          null;
      } else if (!param.time) {
        this.activeCandle = this.candles[this.candles.length - 1] ?? null;
      }
      this.changeDetector.markForCheck();
    });
    this.chartReady = true;
  }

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
    }
    this.activeCandle = this.candles[this.candles.length - 1] ?? null;
  }

  private setAllData(): void {
    this.renderedCandles = this.candles.slice(-1000);
    this.renderedSymbol = this.symbol;
    this.renderedTimeframe = this.timeframe;
    this.candleSeries?.setData(this.renderedCandles.map((candle) => this.toCandlePoint(candle)));
    this.volumeSeries?.setData(this.renderedCandles.map((candle) => this.toVolumePoint(candle)));
    this.activeCandle = this.renderedCandles[this.renderedCandles.length - 1] ?? null;
    this.updatePriceLine();
    this.updateRsiData();
  }

  private syncRsiPane(): void {
    if (!this.chart) return;

    if (!this.rsiEnabled) {
      if (this.rsiSeries) {
        this.chart.removeSeries(this.rsiSeries);
        this.rsiSeries = undefined;
      }
      if (this.chart.panes().length > 1) this.chart.removePane(1);
      this.chart.panes()[0]?.setStretchFactor(1);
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

    for (const [price, title, color] of [
      [70, '70', '#ef4444'],
      [50, '50', '#94a3b8'],
      [30, '30', '#22c55e'],
    ] as const) {
      this.rsiSeries.createPriceLine({
        price,
        color,
        lineWidth: 1,
        lineStyle: 2,
        axisLabelVisible: true,
        title,
      });
    }
    this.updateRsiData();
  }

  private updateRsiData(): void {
    if (!this.rsiEnabled || !this.rsiSeries) {
      this.rsiSeries?.setData([]);
      return;
    }
    const points = new Map<number, number>();
    const rsiPoints = this.rsiData.length > 0
      ? this.rsiData
      : this.calculateRsiFallback();
    for (const point of rsiPoints) {
      if (!Number.isFinite(point.value) || point.timestamp <= 0) continue;
      const timestamp = Math.floor(point.timestamp / 1000) as UTCTimestamp;
      points.set(timestamp, Math.max(0, Math.min(100, point.value)));
    }
    this.rsiSeries.setData(
      Array.from(points.entries())
        .sort(([left], [right]) => left - right)
        .map(([timestamp, value]) => ({ time: timestamp as UTCTimestamp, value })),
    );
  }

  private calculateRsiFallback(): RsiPoint[] {
    if (this.candles.length < 15) return [];

    const period = 14;
    const gains: number[] = [];
    const losses: number[] = [];

    for (let i = 1; i < this.candles.length; i++) {
      const change = this.candles[i].close - this.candles[i - 1].close;
      gains.push(Math.max(change, 0));
      losses.push(Math.max(-change, 0));
    }

    let averageGain = gains.slice(0, period).reduce((sum, value) => sum + value, 0) / period;
    let averageLoss = losses.slice(0, period).reduce((sum, value) => sum + value, 0) / period;
    const points: RsiPoint[] = [];

    const addPoint = (index: number): void => {
      let value = 50;
      if (averageLoss === 0) {
        value = averageGain > 0 ? 100 : 50;
      } else if (averageGain === 0) {
        value = 0;
      } else {
        const rs = averageGain / averageLoss;
        value = 100 - (100 / (1 + rs));
      }
      points.push({
        timestamp: this.candles[index].open_time,
        value,
      });
    };

    addPoint(period);
    for (let i = period + 1; i < this.candles.length; i++) {
      averageGain = ((averageGain * (period - 1)) + gains[i - 1]) / period;
      averageLoss = ((averageLoss * (period - 1)) + losses[i - 1]) / period;
      addPoint(i);
    }
    return points;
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
      markers.push({
        time: Math.floor(candle.open_time / 1000) as UTCTimestamp,
        position: bullish ? 'belowBar' : 'aboveBar',
        color: bullish ? '#22c55e' : signal.direction === 'bearish' ? '#ef4444' : '#a78bfa',
        shape: bullish ? 'arrowUp' : signal.direction === 'bearish' ? 'arrowDown' : 'circle',
        text: signal.title,
      });
    }

    this.markerPlugin.setMarkers(markers);
  }

  private changeBarSpacing(factor: number): void {
    const timeScale = this.chart?.timeScale();
    if (!timeScale) return;
    const currentSpacing = timeScale.options().barSpacing;
    timeScale.applyOptions({ barSpacing: Math.max(2, Math.min(40, currentSpacing * factor)) });
  }

  private isAtLiveEdge(range: LogicalRange | null): boolean {
    return range !== null && range.to >= this.renderedCandles.length - 2;
  }

  private restoreVisibleRange(range: LogicalRange, wasFollowingLive: boolean, offset: number): void {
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
      color: candle.close >= candle.open ? 'rgba(34, 197, 94, 0.35)' : 'rgba(239, 68, 68, 0.35)',
    };
  }
}
