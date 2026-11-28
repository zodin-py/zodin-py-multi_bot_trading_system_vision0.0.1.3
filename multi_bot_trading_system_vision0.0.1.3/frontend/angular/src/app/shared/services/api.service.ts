import { Injectable } from '@angular/core';
import { HttpClient, HttpParams } from '@angular/common/http';
import { map, Observable } from 'rxjs';

import {
  PriceResponse,
  IndicatorsResponse,
  StatusResponse,
  WalletResponse,
  AccountTrade,
  RagAnalysisResponse,
  RagChatResponse,
  RagChatTurn,
  RagSourcesResponse,
  RagStatusResponse,
  NewsResponse,
  CoinsResponse,
  CandleChartData,
  CoinSelectionResponse,
  AnalyzerMetadata,
  AnalyzerCatalog,
  AnalysisSelection,
  AnalysisRunRequest,
  AnalysisResult,
  AnalysisSignal,
  RunAnalysisResponse,
  CandlestickPattern,
  DojiDetails,
  BacktestCatalogResponse,
  BacktestResult,
  ReplayResponse,
} from '../models/api.models';

@Injectable({ providedIn: 'root' })
export class ApiService {
  constructor(private readonly http: HttpClient) {}

  getStatus(): Observable<StatusResponse> {
    return this.http.get<StatusResponse>('/api/status');
  }

  /** Returns the fixed list of supported coin symbols, e.g. ['BTC', 'ETH', ...] */
  getCoins(): Observable<CoinsResponse> {
    return this.http.get<CoinsResponse>('/api/coins');
  }

  /**
   * Fetch live price for the given coin.
   * @param coin coin symbol without USDT suffix, e.g. 'BTC'
   */
  getPrice(coin: string): Observable<PriceResponse> {
    return this.http.get<PriceResponse>('/api/price', {
      params: { coin },
    });
  }

  /**
   * Fetch technical indicators for the given coin and timeframe.
   * @param coin  coin symbol without USDT suffix, e.g. 'BTC'
   * @param tf    timeframe, e.g. '1h'
   */
  getIndicators(coin: string, tf: string = '1h'): Observable<IndicatorsResponse> {
    return this.http.get<IndicatorsResponse>('/api/indicators', {
      params: { coin, tf },
    });
  }

  /** Fetch Binance Spot wallet balances. */
  getWallet(): Observable<WalletResponse> {
    return this.http.get<WalletResponse>('/api/wallet');
  }

  /** Fetch trades history. If n is provided, only the last n entries are returned. */
  getTrades(n?: number): Observable<AccountTrade[]> {
    let params = new HttpParams();
    if (typeof n === 'number' && n > 0) params = params.set('limit', n.toString());
    return this.http.get<AccountTrade[]>('/api/trades', { params });
  }

  getRagStatus(): Observable<RagStatusResponse> {
    return this.http.get<RagStatusResponse>('/api/rag/status');
  }

  getRagSources(): Observable<RagSourcesResponse> {
    return this.http.get<RagSourcesResponse>('/api/rag/sources');
  }

  syncRagSources(): Observable<{ success: boolean; status: string; message: string }> {
    return this.http.post<{ success: boolean; status: string; message: string }>(
      '/api/rag/sync',
      {},
    );
  }

  sendRagChat(
    question: string,
    history: RagChatTurn[],
    topK: number = 5,
  ): Observable<RagChatResponse> {
    return this.http.post<RagChatResponse>('/api/rag/chat', {
      question,
      history,
      top_k: topK,
    });
  }

  getRagAnalysis(requestId: string): Observable<RagAnalysisResponse> {
    return this.http.get<RagAnalysisResponse>(
      `/api/rag/analysis/${encodeURIComponent(requestId)}`,
    );
  }

  /** Collect and fetch latest news from configured sources. */
  getNews(): Observable<NewsResponse> {
    return this.http.get<NewsResponse>('/api/news');
  }

  /** Get stored candle chart data for a specific coin and timeframe. */
  getCoinCandles(
    symbol: string,
    timeframe: string = '5m',
    limit: number = 1000,
  ): Observable<CandleChartData> {
    return this.http.get<CandleChartData>(`/api/coins/${symbol}/candles`, {
      params: { timeframe, limit: limit.toString() },
    });
  }

  /** Refresh candle data for a specific coin and timeframe. */
  refreshCoinCandles(symbol: string, timeframe: string = '5m'): Observable<CoinSelectionResponse> {
    return this.http.post<CoinSelectionResponse>(`/api/coins/${symbol}/select`, { timeframe });
  }

  /** Get catalog of available analysis analyzers. */
  getAnalyzerCatalog(): Observable<AnalyzerCatalog> {
    return this.http
      .get<{ success: boolean; catalog: AnalyzerCatalog }>('/api/analysis/catalog')
      .pipe(map((response) => response.catalog));
  }

  /** Get metadata for a specific analyzer. */
  getAnalyzerMetadata(analyzerId: string): Observable<AnalyzerMetadata> {
    return this.http
      .get<{ success: boolean; metadata: AnalyzerMetadata }>(
        `/api/analysis/metadata/${encodeURIComponent(analyzerId)}`,
      )
      .pipe(map((response) => response.metadata));
  }

  /** Run selected analyzers on candle data. */
  runAnalysis(request: AnalysisRunRequest): Observable<RunAnalysisResponse> {
    return this.http.post<RunAnalysisResponse>('/api/analysis/run', request);
  }

  getBacktestCatalog(): Observable<BacktestCatalogResponse> {
    return this.http.get<BacktestCatalogResponse>('/api/backtest/catalog');
  }

  runBacktest(request: Record<string, unknown>): Observable<{ success: boolean; backtest_id: string; status: string }> {
    return this.http.post<{ success: boolean; backtest_id: string; status: string }>(
      '/api/backtest/run',
      request,
    );
  }

  getBacktest(backtestId: string): Observable<BacktestResult & { success: boolean }> {
    return this.http.get<BacktestResult & { success: boolean }>(`/api/backtest/${encodeURIComponent(backtestId)}`);
  }

  getReplay(
    symbol: string,
    timeframe: string,
    cursor: number,
  ): Observable<ReplayResponse> {
    return this.http.get<ReplayResponse>(`/api/replay/${encodeURIComponent(symbol)}/${encodeURIComponent(timeframe)}`, {
      params: { cursor: cursor.toString() },
    });
  }
}