// Pure, UI-free logic for Wilder RSI and regular divergence detection.
// Spec: Spec.md "RSI Divergence" — sections 2-4. No chart/API dependencies.

export interface DivergenceConfig {
  rsiPeriod: number;
  bullishMaxFirstRsi: number;
  bearishMinFirstRsi: number;
  minBarsBetween: number;
  maxBarsBetween: number;
  pivotLeft: number;
  pivotRight: number;
}

// Defaults from Spec.md section 6 — must stay unchanged.
export const DEFAULT_DIVERGENCE_CONFIG: DivergenceConfig = {
  rsiPeriod: 14,
  bullishMaxFirstRsi: 40,
  bearishMinFirstRsi: 60,
  minBarsBetween: 5,
  maxBarsBetween: 60,
  pivotLeft: 3,
  pivotRight: 3,
};

export interface DivergencePoint {
  index: number;
  price: number;
  rsi: number;
}

export interface Divergence {
  type: 'bullish' | 'bearish';
  p1: DivergencePoint;
  p2: DivergencePoint;
  barsBetween: number;
  confirmedAtIndex: number;
}

/** UI-facing shape for the OHLC-header tooltip (timestamp = confirmation candle). */
export interface DivergenceSignal {
  type: 'bullish' | 'bearish';
  timestamp: number;
  candle_index: number;
  price: number;
  title: string;
  description: string;
}

/**
 * Wilder RSI: RMA smoothing (alpha = 1/period), seeded with the simple
 * average of the first `period` changes. Matches TradingView ta.rsi().
 * The first `period` entries are null.
 */
export function calculateRsi(closes: number[], period = 14): (number | null)[] {
  const rsi: (number | null)[] = new Array(closes.length).fill(null);
  if (closes.length <= period) return rsi;

  let avgGain = 0;
  let avgLoss = 0;
  for (let i = 1; i <= period; i++) {
    const change = closes[i] - closes[i - 1];
    if (change > 0) avgGain += change;
    else avgLoss -= change;
  }
  avgGain /= period;
  avgLoss /= period;

  rsi[period] = rsiFromAverages(avgGain, avgLoss);

  for (let i = period + 1; i < closes.length; i++) {
    const change = closes[i] - closes[i - 1];
    avgGain = (avgGain * (period - 1) + Math.max(change, 0)) / period;
    avgLoss = (avgLoss * (period - 1) + Math.max(-change, 0)) / period;
    rsi[i] = rsiFromAverages(avgGain, avgLoss);
  }

  return rsi;
}

function rsiFromAverages(avgGain: number, avgLoss: number): number {
  if (avgLoss === 0) return avgGain > 0 ? 100 : 50;
  const rs = avgGain / avgLoss;
  return 100 - 100 / (1 + rs);
}

/**
 * Index i is a pivot when values[i] is strictly smaller (type 'low') or
 * strictly greater (type 'high') than the `left` values before and the
 * `right` values after it. Nulls are never pivots and any null neighbor
 * prevents confirmation (warmup region).
 */
export function findPivots(
  values: (number | null)[],
  left: number,
  right: number,
  type: 'low' | 'high',
): number[] {
  const pivots: number[] = [];
  for (let i = left; i < values.length - right; i++) {
    const value = values[i];
    if (value === null) continue;

    let isPivot = true;
    for (let j = i - left; j <= i + right && isPivot; j++) {
      if (j === i) continue;
      const neighbor = values[j];
      if (neighbor === null) {
        isPivot = false;
      } else if (type === 'low') {
        isPivot = neighbor > value;
      } else {
        isPivot = neighbor < value;
      }
    }
    if (isPivot) pivots.push(i);
  }
  return pivots;
}

/**
 * Regular divergence only (no hidden). For every confirmed pivot the
 * immediately preceding pivot of the same type is the first point; if the
 * distance is outside [minBarsBetween, maxBarsBetween] the pivot yields no
 * divergence (no falling back to older pivots). Each divergence is stamped
 * with the confirmation index (p2 + pivotRight) so it never repaints.
 */
export function detectDivergences(
  candles: { high: number; low: number }[],
  rsi: (number | null)[],
  config: DivergenceConfig = DEFAULT_DIVERGENCE_CONFIG,
): Divergence[] {
  if (candles.length === 0 || rsi.length !== candles.length) return [];

  const divergences: Divergence[] = [];
  divergences.push(
    ...detectSide(rsi, candles, config, 'low'),
  );
  divergences.push(
    ...detectSide(rsi, candles, config, 'high'),
  );
  return divergences;
}

function detectSide(
  rsi: (number | null)[],
  candles: { high: number; low: number }[],
  config: DivergenceConfig,
  type: 'low' | 'high',
): Divergence[] {
  const pivots = findPivots(rsi, config.pivotLeft, config.pivotRight, type);
  const result: Divergence[] = [];

  for (let k = 1; k < pivots.length; k++) {
    const p2 = pivots[k];
    const p1 = pivots[k - 1];
    const barsBetween = p2 - p1;
    if (barsBetween < config.minBarsBetween || barsBetween > config.maxBarsBetween) continue;

    const rsiP1 = rsi[p1];
    const rsiP2 = rsi[p2];
    if (rsiP1 === null || rsiP2 === null) continue;

    if (type === 'low') {
      const isBullish =
        candles[p2].low < candles[p1].low &&
        rsiP2 > rsiP1 &&
        rsiP1 < config.bullishMaxFirstRsi;
      if (!isBullish) continue;
      result.push({
        type: 'bullish',
        p1: { index: p1, price: candles[p1].low, rsi: rsiP1 },
        p2: { index: p2, price: candles[p2].low, rsi: rsiP2 },
        barsBetween,
        confirmedAtIndex: p2 + config.pivotRight,
      });
    } else {
      const isBearish =
        candles[p2].high > candles[p1].high &&
        rsiP2 < rsiP1 &&
        rsiP1 > config.bearishMinFirstRsi;
      if (!isBearish) continue;
      result.push({
        type: 'bearish',
        p1: { index: p1, price: candles[p1].high, rsi: rsiP1 },
        p2: { index: p2, price: candles[p2].high, rsi: rsiP2 },
        barsBetween,
        confirmedAtIndex: p2 + config.pivotRight,
      });
    }
  }
  return result;
}
