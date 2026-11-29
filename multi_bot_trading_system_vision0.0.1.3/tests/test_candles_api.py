from unittest.mock import patch


def _api_only_module():
    with patch('backend.services.price_service.PriceService.start'):
        from backend import api_only
    return api_only


def test_api_only_coins_route_matches_frontend_response():
    api_only = _api_only_module()

    response = api_only.app.test_client().get('/api/coins')

    assert response.status_code == 200
    data = response.get_json()
    assert data['success'] is True
    assert 'BTCUSDT' in data['coins']
    assert '5m' in data['timeframes']


def test_api_only_serves_swagger_ui_and_documents_registered_routes():
    api_only = _api_only_module()
    client = api_only.app.test_client()

    docs_response = client.get('/docs/')
    spec_response = client.get('/openapi.json')

    assert docs_response.status_code == 200
    assert b'SwaggerUIBundle' in docs_response.data
    assert spec_response.status_code == 200
    spec = spec_response.get_json()
    assert spec['openapi'] == '3.0.3'
    assert 'get' in spec['paths']['/api/status']
    assert 'post' in spec['paths']['/api/trade/execute']
    assert spec['paths']['/api/trade/execute']['post']['requestBody']['required'] is True


def test_api_only_select_route_fetches_and_persists_candles(monkeypatch):
    api_only = _api_only_module()
    monkeypatch.setattr(api_only.config.config, 'API_TOKEN', '')
    summary = {
        'success': True,
        'candles_loaded': 500,
        'new_candles': 500,
        'duplicates_skipped': 0,
    }
    update = lambda symbol, timeframe: summary
    monkeypatch.setattr(api_only, 'update_candle_data', update)

    response = api_only.app.test_client().post(
        '/api/coins/BTCUSDT/select',
        json={'timeframe': '1h'},
    )

    assert response.status_code == 200
    assert response.get_json()['candles_loaded'] == 500


def test_api_only_trade_execution_stays_protected_without_api_token(monkeypatch):
    api_only = _api_only_module()
    monkeypatch.setattr(api_only.config.config, 'API_TOKEN', '')

    response = api_only.app.test_client().post(
        '/api/trade/execute',
        json={},
    )

    assert response.status_code == 503
    assert response.get_json()['error'] == 'API token is not configured'


def test_api_only_wallet_preserves_transient_failure_reason(monkeypatch):
    from backend.services.wallet_service import WalletService

    api_only = _api_only_module()
    monkeypatch.setattr(
        WalletService,
        'get_wallet_sync',
        lambda _self: {
            'error': 'Wallet fetch failed: NetworkError',
        },
    )

    response = api_only.app.test_client().get('/api/wallet')

    assert response.status_code == 502
    assert response.get_json()['error'] == 'Wallet fetch failed: NetworkError'


def test_api_only_candles_route_returns_latest_requested_candles(monkeypatch):
    api_only = _api_only_module()
    candles = [{'open_time': timestamp} for timestamp in range(5)]
    monkeypatch.setattr(
        api_only,
        'load_candles',
        lambda symbol, timeframe: ({'candles': candles}, True),
    )

    response = api_only.app.test_client().get(
        '/api/coins/BTCUSDT/candles?timeframe=5m&limit=2',
    )

    assert response.status_code == 200
    data = response.get_json()
    assert data['candles'] == candles[-2:]
    assert data['candle_count'] == 5
    assert data['returned_count'] == 2


def test_api_only_trades_route_fetches_binance_history_and_applies_limit(monkeypatch):
    from backend.services.trade_history_service import TradeHistoryService

    api_only = _api_only_module()
    history = [
        {'id': 'BTC/USDT:1'},
        {'id': 'BTC/USDT:2'},
    ]
    requested_limits = []

    def get_trade_history(self, limit):
        requested_limits.append(limit)
        return history

    monkeypatch.setattr(TradeHistoryService, 'get_trade_history_sync', get_trade_history)
    response = api_only.app.test_client().get('/api/trades?limit=2')

    assert response.status_code == 200
    assert response.get_json() == history
    assert requested_limits == [2]


def test_api_only_trades_route_rejects_invalid_limit():
    api_only = _api_only_module()

    response = api_only.app.test_client().get('/api/trades?limit=0')

    assert response.status_code == 400
    assert response.get_json()['error'] == 'limit must be a positive integer'


def test_api_only_trade_execute_route_is_registered(monkeypatch):
    api_only = _api_only_module()
    monkeypatch.setattr(api_only.config.config, 'API_TOKEN', 'test-token')

    response = api_only.app.test_client().post(
        '/api/trade/execute',
        data='not json',
        content_type='application/json',
        headers={'X-API-Token': 'test-token'},
    )

    assert response.status_code == 400
    assert response.get_json()['error_code'] == 'INVALID_JSON'


def test_api_only_root_serves_built_angular_dashboard(monkeypatch, tmp_path):
    api_only = _api_only_module()
    (tmp_path / 'index.html').write_text('<html>dashboard</html>', encoding='utf-8')
    monkeypatch.setattr(api_only, 'ANGULAR_DIST', str(tmp_path))

    response = api_only.app.test_client().get('/')

    assert response.status_code == 200
    assert response.get_data(as_text=True) == '<html>dashboard</html>'


def test_api_only_wallet_route_returns_authentication_error(monkeypatch):
    from ccxt.base.errors import AuthenticationError

    from backend.services.wallet_service import WalletService

    api_only = _api_only_module()

    def reject_credentials(self):
        raise AuthenticationError('private exchange details')

    monkeypatch.setattr(WalletService, 'get_wallet_sync', reject_credentials)

    response = api_only.app.test_client().get('/api/wallet')

    assert response.status_code == 401
    assert response.get_json() == {
        'error': 'Binance API key, IP allow-list, or permissions are invalid',
        'data': None,
    }
