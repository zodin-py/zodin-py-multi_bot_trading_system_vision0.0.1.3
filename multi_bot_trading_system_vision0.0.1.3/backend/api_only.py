"""Multi-Bot Trading System - Flask API and Angular dashboard.

Usage:
    venv/Scripts/python.exe -m backend.api_only

Serves the Angular build and /api/* endpoints on port 5000.
The Angular application must be built before starting the server.
WebSocket provides live price updates in background.
"""

import logging
import os
import sys
from datetime import datetime

# Add project root to path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from ccxt.base.errors import AuthenticationError
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
from flask_swagger_ui import get_swaggerui_blueprint
from werkzeug.utils import safe_join

from backend import config
from backend.services.indicators_service import IndicatorService
from backend.services.price_service import PriceService
from backend.hourly_trading_manager import HourlyTradingManager
from backend.services.Start_signal import berlin_now
from backend.api.trade_endpoints import trade_api
from backend.analyzers.engine import AnalysisEngine
from backend.analyzers.registry import AnalyzerRegistry
from backend.News_card.news_service import collect_news, get_news_items
from backend.candles.manager import load_candles, update_candle_data
from backend.backtesting_service import backtest_manager, validate_candles
from backend.rag import default_config
from backend.rag.rag_service import (
    RagConfigurationError,
    RagService,
    RagServiceError,
)
from backend.swagger import build_openapi_spec

# --- Logging ---------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
)
logger = logging.getLogger(__name__)

# --- App -------------------------------------------------------------------

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'trading_system_secret_key')
ANGULAR_DIST = os.path.join(
    PROJECT_ROOT, 'frontend', 'angular', 'dist', 'angular', 'browser'
)
CORS(app, origins=["http://localhost:5000", "http://127.0.0.1:5000",
                   "http://localhost:4200", "http://127.0.0.1:4200"])
app.register_blueprint(trade_api)


@app.before_request
def require_api_token_for_post_requests():
    if request.method != "POST":
        return None
    if request.endpoint == "api_coin_select":
        return None
    expected = str(getattr(config.config, "API_TOKEN", "")).strip()
    if not expected:
        return jsonify({"status": "ERROR", "error": "API token is not configured"}), 503
    if request.headers.get("X-API-Token") != expected:
        return jsonify({"status": "ERROR", "error": "Unauthorized"}), 401
    return None

swagger_ui = get_swaggerui_blueprint(
    "/docs",
    "/openapi.json",
    config={
        "app_name": "Multi-Bot Trading System API",
        "tryItOutEnabled": True,
    },
)
app.register_blueprint(swagger_ui, url_prefix="/docs")

# --- Services --------------------------------------------------------------

price_service = PriceService()
indicators_service = IndicatorService()

# Initialize RAG service
rag_service = RagService(config=default_config)

# Initialize analysis engine with registry
analyzer_registry = AnalyzerRegistry()

# Register built-in analyzers
from backend.analyzers.indicators.ema import EMAIndicator
from backend.analyzers.indicators.rsi import RSIIndicator
from backend.analyzers.indicators.macd import MACDIndicator
from backend.analyzers.patterns.hammer import HammerPattern
from backend.analyzers.patterns.doji import DojiPattern

analyzer_registry.register(EMAIndicator())
analyzer_registry.register(RSIIndicator())
analyzer_registry.register(MACDIndicator())
analyzer_registry.register(HammerPattern())
analyzer_registry.register(DojiPattern())

analysis_engine = AnalysisEngine(analyzer_registry)
hourly_trading_manager = HourlyTradingManager(
    analysis_engine=analysis_engine,
)

# Start WebSocket price stream immediately
PriceService.start()
hourly_trading_manager.start()

# --- Routes ----------------------------------------------------------------

@app.route('/openapi.json')
def openapi_document():
    """Return the OpenAPI specification for the registered API routes."""
    return jsonify(build_openapi_spec(app))


@app.route('/api/price')
def api_price():
    """Get live price for a coin (instant from cache)."""
    coin = request.args.get('coin', '').strip()
    if not coin:
        return jsonify({"error": "Missing coin parameter", "data": None}), 400

    result = price_service.get_price_sync(coin)
    if result is None or 'error' in result:
        return jsonify({"error": "Coin not found", "data": None}), 404

    return jsonify(result)


@app.route('/api/coins')
def api_coins():
    """Return supported coins and candle timeframes."""
    return jsonify({
        'success': True,
        'coins': config.COINS,
        'timeframes': config.TIMEFRAMES,
    })


@app.route('/api/coins/<symbol>/candles')
def api_coin_candles(symbol: str):
    """Get stored candle data for a supported symbol and timeframe."""
    timeframe = request.args.get('timeframe', '5m').strip()
    if timeframe not in config.TIMEFRAMES:
        timeframe = '5m'

    try:
        limit = max(1, min(int(request.args.get('limit', 100)), 1000))
    except (ValueError, TypeError):
        limit = 100

    if symbol not in config.COINS:
        return jsonify({
            'success': False,
            'error': f"Symbol '{symbol}' not in supported coins list",
        }), 400

    candle_data, success = load_candles(symbol, timeframe)
    if not success or not candle_data:
        return jsonify({
            'success': False,
            'error': 'No candle data available',
            'candles': [],
            'candle_count': 0,
        }), 404

    candles = candle_data.get('candles', [])
    return jsonify({
        'success': True,
        'symbol': symbol,
        'timeframe': timeframe,
        'candles': candles[-limit:],
        'candle_count': len(candles),
        'returned_count': min(len(candles), limit),
    })


@app.route('/api/coins/<symbol>/select', methods=['POST'])
def api_coin_select(symbol: str):
    """Fetch and persist candle data for a supported symbol/timeframe."""
    data = request.get_json(silent=True) or {}
    timeframe = data.get('timeframe', '5m')
    if timeframe not in config.TIMEFRAMES:
        timeframe = '5m'

    if symbol not in config.COINS:
        return jsonify({
            'success': False,
            'error': f"Symbol '{symbol}' not in supported coins list",
        }), 400

    update_summary = update_candle_data(symbol, timeframe)
    if not update_summary['success']:
        return jsonify({
            'success': False,
            'error': update_summary.get('error', 'Failed to update candle data'),
        }), 500

    return jsonify({
        'success': True,
        'symbol': symbol,
        'timeframe': timeframe,
        'candles_loaded': update_summary['candles_loaded'],
        'new_candles': update_summary['new_candles'],
        'duplicates_skipped': update_summary['duplicates_skipped'],
        'message': f'Candle data updated for {symbol}/{timeframe}',
    })


@app.route('/api/indicators')
def api_indicators():
    """Get technical indicators (RSI, MACD, EMA)."""
    coin = request.args.get("coin", "").strip()
    if not coin:
        return jsonify({"error": "Coin parameter is required", "data": None}), 400

    tf = request.args.get("tf", "1h").strip()
    if tf not in config.TIMEFRAMES:
        tf = "1h"

    result = indicators_service.get_indicators(coin, tf)
    if result is None:
        return jsonify({"error": "Coin not found", "data": None}), 404

    return jsonify(result)


@app.route('/api/news')
def api_news():
    """Get latest news from configured sources."""
    try:
        result = collect_news()
        items = get_news_items()
        return jsonify({
            "success": True,
            "total_new": result.get("total_new", 0),
            "total_items": len(items),
            "items": items[:50],
        })
    except Exception as e:
        logger.error(f"Error collecting news: {e}")
        return jsonify({
            "success": False,
            "error": str(e),
            "total_new": 0,
            "total_items": 0,
            "items": [],
        }), 500


@app.route('/api/settings', methods=['GET', 'POST'])
def api_settings():
    """Get or update current symbol/timeframe settings."""
    if request.method == 'POST':
        data = request.json or {}
        return jsonify({'success': True, **data})
    return jsonify({'symbol': 'BTCUSDT', 'timeframe': '1h'})


@app.route('/api/wallet')
def api_wallet():
    """Get Binance Spot wallet balances."""
    from backend.services.wallet_service import WalletService
    try:
        wallet_service = WalletService()
        result = wallet_service.get_wallet_sync()
        if result is None:
            return jsonify({"error": "Could not fetch wallet", "data": None}), 502
        if 'error' in result:
            return jsonify({"error": result['error'], "data": None}), 502
        return jsonify(result)
    except ValueError as e:
        # API keys not configured
        return jsonify({"error": str(e), "data": None}), 401
    except AuthenticationError:
        logger.warning("Binance rejected wallet credentials or permissions")
        return jsonify({
            "error": "Binance API key, IP allow-list, or permissions are invalid",
            "data": None,
        }), 401
    except Exception as e:
        logger.error("Wallet service error: %s", type(e).__name__)
        return jsonify({"error": "Wallet service error", "data": None}), 502


@app.route('/api/rag/status', methods=['GET'])
def api_rag_status():
    """Get RAG system status."""
    info = rag_service.get_system_info()
    return jsonify({
        "success": True,
        "status": "ready" if rag_service._is_built else "not_built",
        "system_info": info,
    })


@app.route('/api/rag/indices', methods=['POST'])
def api_rag_build_indices():
    """Compatibility endpoint for rebuilding the local RAG index."""
    try:
        result = rag_service.build_indices(force_rebuild=True)
        status_code = 200 if result["status"] == "success" else 422
        return jsonify({"success": status_code == 200, **result}), status_code
    except RagServiceError as error:
        logger.warning("RAG index rebuild failed: %s", error)
        return jsonify({"success": False, "error": str(error)}), 500


@app.route('/api/rag/sync', methods=['POST'])
def api_rag_sync():
    """Check JSON sources and atomically update the active RAG index."""
    try:
        result = rag_service.build_indices()
        success = result["status"] in ("success", "unchanged")
        return jsonify({"success": success, **result}), 200 if success else 422
    except RagServiceError as error:
        logger.warning("RAG source synchronization failed: %s", error)
        return jsonify({"success": False, "error": str(error)}), 500


@app.route('/api/rag/sources', methods=['GET'])
def api_rag_sources():
    """List indexed JSON sources without exposing their contents."""
    return jsonify({"success": True, "sources": rag_service.get_sources()})


@app.route('/api/rag/analysis/<request_id>', methods=['GET'])
def api_rag_analysis(request_id: str):
    """Return retrieval and context diagnostics for one chat request."""
    analysis = rag_service.get_analysis(request_id)
    if analysis is None:
        return jsonify({
            "success": False,
            "error": "Analysis not found or expired",
        }), 404
    return jsonify({"success": True, "analysis": analysis})


@app.route('/api/rag/chat', methods=['POST'])
def api_rag_chat():
    """Answer a question using retrieved JSON records and the configured LLM."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "A JSON request body is required"}), 400
    question = data.get("question")
    if not isinstance(question, str) or not question.strip():
        return jsonify({"success": False, "error": "question is required"}), 400
    history = data.get("history", [])
    if not isinstance(history, list) or any(
        not isinstance(turn, dict)
        or turn.get("role") not in ("user", "assistant")
        or not isinstance(turn.get("content"), str)
        for turn in history
    ):
        return jsonify({
            "success": False,
            "error": "history must be a list of user/assistant messages",
        }), 400
    if len(history) > 12 or any(len(turn["content"]) > 4000 for turn in history):
        return jsonify({
            "success": False,
            "error": "history is limited to 12 messages of 4000 characters each",
        }), 400

    top_k = data.get("top_k", 5)
    try:
        result = rag_service.chat(question, top_k=top_k, history=history)
        return jsonify({"success": True, **result})
    except ValueError as error:
        return jsonify({"success": False, "error": str(error)}), 400
    except RagConfigurationError as error:
        return jsonify({
            "success": False,
            "error": str(error),
            "request_id": error.request_id,
        }), 503
    except RagServiceError as error:
        logger.warning("RAG chat failed: %s", error)
        return jsonify({
            "success": False,
            "error": str(error),
            "request_id": error.request_id,
        }), 502


@app.route('/api/rag/search', methods=['POST'])
def api_rag_search():
    """Search the RAG system."""
    data = request.get_json(silent=True) or {}
    query = data.get("query", "").strip()
    top_k = data.get("top_k", 10)

    if not query:
        return jsonify({
            "success": False,
            "error": "Query parameter is required",
        }), 400

    try:
        result = rag_service.search(query, top_k=top_k)
        if result["status"] not in ("success",):
            return jsonify({
                "success": False,
                "error": result.get("message", "RAG index is not ready"),
                "status": result["status"],
                "analysis": result.get("analysis"),
            }), 503
        return jsonify({
            "success": result["status"] == "success",
            "query": query,
            "num_results": result.get("num_results", 0),
            "context": result.get("context", ""),
            "sources": result.get("sources", []),
            "analysis": result.get("analysis", {}),
        })
    except ValueError as error:
        return jsonify({"success": False, "error": str(error)}), 400
    except RagServiceError as error:
        logger.warning("RAG search failed: %s", error)
        return jsonify({"success": False, "error": str(error)}), 500


@app.route('/api/analysis/run', methods=['POST'])
def api_analysis_run():
    """Run technical analysis on selected analyzers.

    Expected request body:
    {
        "symbol": "BTCUSDT",
        "timeframe": "1h",
        "mode": "current" or "history",
        "selected": [
            {
                "analyzer_id": "indicator.rsi",
                "mode": "current",
                "config": {"length": 14, "source": "close", "overbought": 70, "oversold": 30}
            },
            {
                "analyzer_id": "pattern.hammer",
                "mode": "history",
                "config": {"body_ratio_threshold": 0.3, "lower_shadow_ratio": 2.0}
            }
        ]
    }

    Returns analysis results for each selected analyzer.
    """
    data = request.get_json(silent=True) or {}
    symbol = data.get("symbol", "").strip()
    timeframe = data.get("timeframe", "1h").strip()
    mode = data.get("mode", "current").strip()
    selected = data.get("selected", [])

    if not symbol:
        return jsonify({"error": "Symbol is required", "data": None}), 400

    if timeframe not in config.TIMEFRAMES:
        return jsonify({"error": f"Timeframe '{timeframe}' not supported", "data": None}), 400

    # Load candle data
    candle_data, success = load_candles(symbol, timeframe)
    if not success or not candle_data:
        return jsonify({
            "error": "No candle data available",
            "data": None,
        }), 404

    candles = candle_data.get("candles", [])
    if not candles:
        return jsonify({
            "error": "No candle data available",
            "data": None,
        }), 404

    # Run analysis via the engine
    result = analysis_engine.run_analysis(
        symbol=symbol,
        timeframe=timeframe,
        mode=mode,
        selected=selected,
        all_candles=candles,
    )

    return jsonify(result)


@app.route('/api/analysis/catalog', methods=['GET'])
def api_analysis_catalog():
    """Get the catalog of available analysis analyzers.

    Returns:
        Dict with categories: indicators, patterns, strategies
        each containing list of analyzer metadata with IDs, names, descriptions
    """
    catalog = analysis_engine.get_available_analyzers()
    return jsonify({
        "success": True,
        "catalog": catalog,
    })


@app.route('/api/analysis/metadata/<analyzer_id>', methods=['GET'])
def api_analysis_metadata(analyzer_id: str):
    """Get metadata for a specific analyzer.

    Args:
        analyzer_id: The analyzer ID (e.g., 'indicator.rsi', 'pattern.hammer')

    Returns:
        Metadata dict for the analyzer
    """
    metadata = analysis_engine.get_analyzer_metadata(analyzer_id)
    if metadata is None:
        return jsonify({
            "error": f"Analyzer '{analyzer_id}' not found",
            "data": None,
        }), 404

    analyzer = analyzer_registry.get(analyzer_id)
    if analyzer is not None:
        metadata = {**metadata, "default_config": analyzer.get_default_config()}

    return jsonify({
        "success": True,
        "metadata": metadata,
    })


@app.route('/api/status')
def api_status():
    """API health check."""
    return jsonify({
        'mode': 'api-only',
        'status': 'running',
        'timestamp': datetime.now().isoformat(),
        'analyzers_loaded': list(analysis_engine.registry._analyzers.keys()) if hasattr(analysis_engine.registry, '_analyzers') else [],
    })


@app.route('/api/backtest/catalog', methods=['GET'])
def api_backtest_catalog():
    return jsonify(backtest_manager.catalog())


@app.route('/api/backtest/run', methods=['POST'])
def api_backtest_run():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "error": {"code": "INVALID_REQUEST", "message": "A JSON request body is required"},
        }), 400

    symbol = str(data.get("symbol", "")).strip()
    timeframe = str(data.get("timeframe", "")).strip()
    strategy_id = str(data.get("strategy_id", "")).strip()
    if not symbol or not timeframe or not strategy_id:
        return jsonify({
            "success": False,
            "error": {"code": "INVALID_REQUEST", "message": "symbol, timeframe and strategy_id are required"},
        }), 400
    if symbol not in config.COINS:
        return jsonify({
            "success": False,
            "error": {"code": "INVALID_CANDLE_DATA", "message": f"Unknown symbol: {symbol}"},
        }), 400
    if timeframe not in config.TIMEFRAMES:
        return jsonify({
            "success": False,
            "error": {"code": "INVALID_REQUEST", "message": f"Unknown timeframe: {timeframe}"},
        }), 400

    return jsonify(backtest_manager.start(data))


@app.route('/api/backtest/<backtest_id>', methods=['GET'])
def api_backtest_result(backtest_id: str):
    record = backtest_manager.get(backtest_id)
    if record is None:
        return jsonify({
            "success": False,
            "error": {"code": "BACKTEST_NOT_FOUND", "message": "Backtest not found"},
        }), 404
    return jsonify({"success": True, **record})


@app.route('/api/backtest', methods=['GET'])
def api_backtest_list():
    return jsonify(backtest_manager.list())


@app.route('/api/replay/<symbol>/<timeframe>', methods=['GET'])
def api_replay_candles(symbol: str, timeframe: str):
    if symbol not in config.COINS:
        return jsonify({
            "success": False,
            "error": {"code": "INVALID_CANDLE_DATA", "message": f"Unknown symbol: {symbol}"},
        }), 400
    if timeframe not in config.TIMEFRAMES:
        return jsonify({
            "success": False,
            "error": {"code": "INVALID_REQUEST", "message": f"Unknown timeframe: {timeframe}"},
        }), 400

    data, loaded = load_candles(symbol, timeframe)
    if not loaded:
        return jsonify({
            "success": False,
            "error": {"code": "NO_CANDLE_DATA", "message": "No candle data available"},
            "candles": [],
        }), 404

    candles, issues = validate_candles(data.get("candles", []))
    try:
        start_time = int(request.args.get("start_time", candles[0]["open_time"] if candles else 0))
        end_time = int(request.args.get("end_time", candles[-1]["close_time"] if candles else 0))
        cursor = int(request.args.get("cursor", end_time))
    except (TypeError, ValueError):
        return jsonify({
            "success": False,
            "error": {"code": "INVALID_DATE_RANGE", "message": "Invalid replay timestamps"},
        }), 400

    visible = [
        candle for candle in candles
        if candle["open_time"] >= start_time
        and candle["close_time"] <= end_time
        and candle["close_time"] <= cursor
    ]
    if not visible:
        return jsonify({
            "success": False,
            "error": {"code": "INVALID_DATE_RANGE", "message": "Replay range contains no candles"},
            "candles": [],
        }), 404

    return jsonify({
        "success": True,
        "symbol": symbol,
        "timeframe": timeframe,
        "cursor": cursor,
        "range": {"start_time": start_time, "end_time": end_time},
        "validation_issues": issues,
        "candles": visible,
        "candle_count": len(visible),
        "has_future_candles": any(candle["close_time"] > cursor for candle in candles),
    })


@app.route('/api/risk/status')
def api_risk_status():
    """Return persisted hourly risk-manager state."""
    return jsonify(hourly_trading_manager.risk_manager.state_store.load())


@app.route('/api/bot/status')
def api_bot_status():
    """Return trading mode, recent execution, next schedule and stop reason."""
    state = hourly_trading_manager.risk_manager.state_store.load()
    latest_run = hourly_trading_manager.trading_store.latest_run()
    next_run = hourly_trading_manager.next_full_hour_plus_grace(
        berlin_now()
    )
    return jsonify({
        "mode": str(getattr(config.config, "TRADING_MODE", "paper")).lower(),
        "last_run": latest_run,
        "next_run": next_run.isoformat(),
        "stop_reason": state.get("stop_reasons", []),
        "status": state.get("status", "RUNNING"),
    })


@app.route('/api/bot/runs')
def api_bot_runs():
    """Return recent hourly runs with their recorded signal reasons."""
    try:
        limit = max(1, min(int(request.args.get("limit", 20)), 100))
    except (TypeError, ValueError):
        return jsonify({"error": "limit must be an integer between 1 and 100"}), 400
    return jsonify({"runs": hourly_trading_manager.trading_store.recent_runs(limit)})


@app.route('/api/positions')
def api_positions():
    """Return recent open and closed positions."""
    try:
        limit = max(1, min(int(request.args.get("limit", 100)), 500))
    except (TypeError, ValueError):
        return jsonify({"error": "limit must be an integer between 1 and 500"}), 400
    return jsonify({
        "positions": hourly_trading_manager.trading_store.list_positions(limit),
    })


@app.route('/api/hourly/run', methods=['POST'])
def api_hourly_run():
    """Run the hourly trading manager once, protected against overlap."""
    result = hourly_trading_manager.run_once()
    return jsonify(result), 409 if result.get("status") == "ERROR" and "running" in str(result.get("error", "")).lower() else 200


@app.route('/api/risk/manual-stop', methods=['POST'])
def api_manual_stop():
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason", "Manueller Stop")).strip() or "Manueller Stop"
    return jsonify(hourly_trading_manager.risk_manager.manual_stop(reason))


@app.route('/api/risk/manual-resume', methods=['POST'])
def api_manual_resume():
    return jsonify(hourly_trading_manager.risk_manager.manual_resume())


@app.route('/api/trades')
def api_get_trades():
    """Get recent Binance Spot account trades for configured pairs."""
    from backend.services.trade_history_service import (
        BinanceCredentialsError,
        TradeHistoryService,
    )

    limit_value = request.args.get('limit', default='100')
    try:
        limit = int(limit_value)
        if limit < 1:
            raise ValueError
    except ValueError:
        return jsonify({'error': 'limit must be a positive integer'}), 400

    limit = min(limit, 1000)
    try:
        trades = TradeHistoryService().get_trade_history_sync(limit)
        return jsonify(trades)
    except BinanceCredentialsError as error:
        return jsonify({'error': str(error)}), 401
    except AuthenticationError:
        logger.warning("Binance rejected trade-history credentials or permissions")
        return jsonify({
            'error': 'Binance credentials or account read permissions are invalid',
        }), 401
    except Exception as error:
        logger.error("Trade history service error: %s", type(error).__name__)
        return jsonify({'error': 'Could not fetch Binance trade history'}), 502


@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def serve_angular(path: str):
    """Serve the built Angular dashboard and route browser paths to its SPA."""
    if path == 'api' or path.startswith('api/'):
        return jsonify({'error': 'Not found'}), 404

    index_file = os.path.join(ANGULAR_DIST, 'index.html')
    if not os.path.isfile(index_file):
        return jsonify({
            'error': (
                'Angular build not found. Run npm install and npm run build '
                'in frontend/angular.'
            )
        }), 503

    requested_file = safe_join(ANGULAR_DIST, path) if path else None
    if requested_file and os.path.isfile(requested_file):
        return send_from_directory(ANGULAR_DIST, path)
    return send_from_directory(ANGULAR_DIST, 'index.html')


# --- Main ------------------------------------------------------------------

if __name__ == '__main__':
    logger.info("Starting API-only server (WebSocket price feed)…")
    try:
        app.run(
            debug=False,
            host=config.DASHBOARD_HOST,
            port=config.DASHBOARD_PORT,
            use_reloader=False,
        )
    finally:
        hourly_trading_manager.stop()
        PriceService.stop()
