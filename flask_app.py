import json
from flask import Flask, render_template, jsonify, request
import os
import threading
import logging
import time
from collections import deque
from fetchers import EXCHANGE_IDS   # 只為了讓 index.html 知道欄位順序
import zlib
from functools import lru_cache
from sqlalchemy import func, select
from funding_prediction.database import (
    FundingHistory,
    FundingSnapshot,
    FuturesKline,
    ModelEvaluation,
    Prediction,
    TrackedSymbol,
    initialize_database as initialize_prediction_database,
    make_session as make_prediction_session,
)
from funding_prediction.predictor import default_model_path
from funding_prediction.local_cache import (
    cache_updated_at,
    get_cached,
    initialize_cache,
    replace_cache,
)
import joblib
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger(__name__)

app = Flask(__name__)

from rate_database import get_snapshot, initialize_database, replace_snapshot

initialize_database()
initialize_cache()

API_SECRET = os.environ.get('API_SECRET', '4132')

_ai_rate_lock = threading.Lock()
_ai_request_times = deque()
_ai_slots = threading.BoundedSemaphore(2)
AI_CHAT_LIMIT_PER_MINUTE = max(1, int(os.environ.get('AI_CHAT_LIMIT_PER_MINUTE', '4')))


# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return render_template('index.html', exchanges=EXCHANGE_IDS)


@app.route('/predictions')
def funding_predictions_page():
    return render_template('predictions.html')


@lru_cache(maxsize=1)
def _funding_model_bundle():
    model_path = default_model_path()
    if not model_path.is_file():
        raise FileNotFoundError(f'預測模型檔不存在：{model_path}')
    return joblib.load(model_path)


def _funding_model_info():
    bundle = _funding_model_bundle()
    return bundle, f"{bundle['selected_model']}:{bundle['selected_strategy']}"


_predict_lock = threading.Lock()

def _predict_in_background():
    started = time.monotonic()
    try:
        from funding_prediction.predictor import generate_predictions
        result = generate_predictions()
        logger.info('預測完成，耗時 %.1f 秒：%s', time.monotonic() - started, result)
    except Exception:
        logger.exception('預測失敗，耗時 %.1f 秒', time.monotonic() - started)
    finally:
        _predict_lock.release()
        _refresh_funding_cache_in_background(wait=True)

@app.route('/api/funding/predict', methods=['POST'])
def api_funding_predict():
    if not _predict_lock.acquire(blocking=False):
        return jsonify({'status': 'already running'}), 409
    threading.Thread(target=_predict_in_background, daemon=True).start()
    return jsonify({'status': 'accepted'}), 202


def _build_funding_cache_snapshot():
    """Read Neon once and build the complete dashboard snapshot off-request."""
    initialize_prediction_database()
    bundle, model_label = _funding_model_info()
    run_id = str(bundle['run_id'])
    with make_prediction_session() as session:
        active_count = session.scalar(
            select(func.count()).select_from(TrackedSymbol)
            .where(TrackedSymbol.is_active.is_(True))
        ) or 0
        latest_market_time = session.scalar(
            select(func.max(FuturesKline.close_time))
        )
        latest_snapshot_time = session.scalar(
            select(func.max(FundingSnapshot.snapshot_time))
        )
        latest_prediction_time = session.scalar(
            select(func.max(Prediction.prediction_time))
            .where(Prediction.model_run_id == run_id)
        )
        evaluation = session.get(
            ModelEvaluation,
            (run_id, model_label, f"{bundle['selected_strategy']}_test"),
        )
        evaluations = session.scalars(
            select(ModelEvaluation)
            .where(
                ModelEvaluation.run_id == run_id,
                ModelEvaluation.scope.in_(['shared_test', 'per_symbol_test']),
            )
            .order_by(ModelEvaluation.scope, ModelEvaluation.mae)
        ).all()
        tracked_rows = session.scalars(
            select(TrackedSymbol).where(TrackedSymbol.is_active.is_(True))
        ).all()
        tracked = {row.symbol: int(row.market_cap_rank) for row in tracked_rows}
        prediction_rows = session.scalars(
            select(Prediction)
            .where(Prediction.model_run_id == run_id, Prediction.model_name == model_label)
            .order_by(Prediction.prediction_time.desc())
            .limit(max(200, len(tracked) * 48))
        ).all()
        symbols = list(tracked)
        if symbols:
            actual_ranked = select(
                FundingHistory.symbol,
                FundingHistory.funding_time,
                FundingHistory.funding_rate,
                func.row_number().over(
                    partition_by=FundingHistory.symbol,
                    order_by=FundingHistory.funding_time.desc(),
                ).label('row_num'),
            ).where(FundingHistory.symbol.in_(symbols)).subquery()
            actual_rows = session.execute(
                select(actual_ranked)
                .where(actual_ranked.c.row_num <= 60)
                .order_by(actual_ranked.c.symbol, actual_ranked.c.funding_time.desc())
            ).all()
            history_ranked = select(
                Prediction.symbol,
                Prediction.target_funding_time,
                Prediction.prediction_time,
                Prediction.predicted_funding_rate,
                Prediction.actual_funding_rate,
                func.row_number().over(
                    partition_by=Prediction.symbol,
                    order_by=(Prediction.target_funding_time.desc(), Prediction.prediction_time.desc()),
                ).label('row_num'),
            ).where(
                Prediction.symbol.in_(symbols),
                Prediction.model_run_id == run_id,
                Prediction.model_name == model_label,
            ).subquery()
            history_prediction_rows = session.execute(
                select(history_ranked)
                .where(history_ranked.c.row_num <= 300)
                .order_by(
                    history_ranked.c.symbol,
                    history_ranked.c.target_funding_time.desc(),
                    history_ranked.c.prediction_time.desc(),
                )
            ).all()
        else:
            actual_rows = []
            history_prediction_rows = []

    overview = {
        'tracked_symbols': int(active_count),
        'latest_market_time': int(latest_market_time) if latest_market_time is not None else None,
        'latest_snapshot_time': int(latest_snapshot_time) if latest_snapshot_time is not None else None,
        'latest_prediction_time': int(latest_prediction_time) if latest_prediction_time is not None else None,
        'model_run_id': run_id,
        'selected_model': model_label,
        'validation_macro_mae': float(bundle['validation_macro_mae']),
        'test_metrics': ({
            'mae': float(evaluation.mae), 'rmse': float(evaluation.rmse),
            'r2': float(evaluation.r2),
            'median_absolute_error': float(evaluation.median_absolute_error),
            'sample_count': int(evaluation.sample_count),
        } if evaluation else None),
        'model_evaluations': [{
            'model_name': row.model_name, 'scope': row.scope,
            'mae': float(row.mae), 'rmse': float(row.rmse), 'r2': float(row.r2),
            'median_absolute_error': float(row.median_absolute_error),
            'sample_count': int(row.sample_count),
        } for row in evaluations],
    }
    latest_by_symbol = {}
    for row in prediction_rows:
        latest_by_symbol.setdefault(row.symbol, row)
    predictions = []
    for row in latest_by_symbol.values():
        predictions.append({
            'symbol': row.symbol,
            'market_cap_rank': tracked.get(row.symbol),
            'current_funding_rate': row.current_funding_rate,
            'predicted_funding_rate': float(row.predicted_funding_rate),
            'actual_funding_rate': row.actual_funding_rate,
            'next_funding_time': int(row.target_funding_time),
            'prediction_time': int(row.prediction_time),
            'model_name': row.model_name,
        })
    predictions.sort(key=lambda item: (item['market_cap_rank'] or 9999, item['symbol']))

    evaluations_payload = [{
        'model_name': row.model_name, 'scope': row.scope,
        'mae': float(row.mae), 'rmse': float(row.rmse), 'r2': float(row.r2),
        'median_absolute_error': float(row.median_absolute_error),
        'sample_count': int(row.sample_count),
    } for row in evaluations]

    actual_by_symbol = {}
    for row in actual_rows:
        entries = actual_by_symbol.setdefault(row.symbol, [])
        if len(entries) < 60:
            entries.append({'time': int(row.funding_time), 'rate': float(row.funding_rate)})
    predicted_by_symbol = {}
    settled_details_by_symbol = {}
    for row in history_prediction_rows:
        by_target = predicted_by_symbol.setdefault(row.symbol, {})
        by_target.setdefault(int(row.target_funding_time), {
            'time': int(row.target_funding_time),
            'predicted': float(row.predicted_funding_rate),
            'actual': float(row.actual_funding_rate) if row.actual_funding_rate is not None else None,
        })
        if row.actual_funding_rate is not None:
            details = settled_details_by_symbol.setdefault(row.symbol, [])
            if len(details) < 60:
                predicted_val = float(row.predicted_funding_rate)
                actual_val = float(row.actual_funding_rate)
                details.append({
                    'target_time': int(row.target_funding_time),
                    'prediction_time': int(row.prediction_time),
                    'predicted': predicted_val,
                    'actual': actual_val,
                    'diff': predicted_val - actual_val,
                })
    payloads = {
        'overview': overview,
        'predictions': {'predictions': predictions, 'count': len(predictions)},
        'evaluations': {'evaluations': evaluations_payload},
    }
    for symbol in symbols:
        comparisons = predicted_by_symbol.get(symbol, {})
        # The page only needs a bounded recent window for its chart.
        comparison_rows = [comparisons[key] for key in sorted(comparisons)[-300:]]
        payloads[f'history:{symbol}'] = {
            'symbol': symbol,
            'actual_funding': list(reversed(actual_by_symbol.get(symbol, []))),
            'predicted_vs_actual': comparison_rows,
            'settled_details': settled_details_by_symbol.get(symbol, []),
        }
    return payloads


_funding_cache_refresh_lock = threading.Lock()
_funding_cache_refresh_state = {'status': 'starting', 'error_type': None}


def _refresh_funding_cache_in_background(wait=False):
    if not _funding_cache_refresh_lock.acquire(blocking=wait):
        return
    _funding_cache_refresh_state.update(status='refreshing', error_type=None)
    try:
        snapshot = _build_funding_cache_snapshot()
        count = replace_cache(snapshot)
        _funding_cache_refresh_state.update(status='ready', error_type=None)
        logger.info('Funding 頁面本地快取已更新：%s 個資料集', count)
    except Exception as exc:
        _funding_cache_refresh_state.update(status='failed', error_type=type(exc).__name__)
        logger.exception('Funding 頁面快取更新失敗；保留上次快取')
    finally:
        _funding_cache_refresh_lock.release()


def _schedule_funding_cache_refresh():
    threading.Thread(
        target=_refresh_funding_cache_in_background,
        name='funding-cache-refresh',
        daemon=True,
    ).start()


def _get_funding_cache(key: str):
    try:
        payload = get_cached(key)
    except Exception:
        logger.exception('讀取 Funding 本地快取失敗：%s', key)
        payload = None
    if payload is None:
        _schedule_funding_cache_refresh()
        return None
    payload['cache_updated_at'] = cache_updated_at()
    return payload


def _cache_not_ready_response():
    state = dict(_funding_cache_refresh_state)
    error_type = state.get('error_type')
    message = (
        f"Funding 快取建立失敗（{error_type}），請查看 Render Logs。"
        if error_type else 'Funding 快取正在背景載入，請稍後重試。'
    )
    return jsonify({'error': message, 'cache_ready': False, **state}), 503


@app.route('/api/funding/cache-status')
def api_funding_cache_status():
    """Expose non-sensitive cache diagnostics for a cold-start cache miss."""
    updated_at = cache_updated_at()
    state = dict(_funding_cache_refresh_state)
    return jsonify({**state, 'cache_updated_at': updated_at})


@app.route('/api/funding/overview')
def api_funding_overview():
    payload = _get_funding_cache('overview')
    return (jsonify(payload), 200) if payload is not None else (
        _cache_not_ready_response()
    )


@app.route('/api/funding/predictions')
def api_funding_predictions():
    payload = _get_funding_cache('predictions')
    if payload is None:
        return _cache_not_ready_response()

    # The existing phone worker uploads Binance's current rate more frequently
    # than the ML sync. Read that live snapshot SQLite on every dashboard request
    # so this display field does not wait for a Neon sync/prediction refresh.
    try:
        rate_snapshot = get_snapshot()
        live_rates = {}
        for item in rate_snapshot.get('data', []):
            symbol = str(item.get('symbol', '')).strip().upper()
            if symbol and not symbol.endswith('USDT'):
                symbol += 'USDT'
            value = item.get('binance_rate')
            if symbol and value is not None:
                live_rates[symbol] = float(value)
        for row in payload.get('predictions', []):
            current_rate = live_rates.get(row['symbol'])
            if current_rate is not None:
                row['current_funding_rate'] = current_rate
        payload['live_funding_updated_at'] = rate_snapshot.get('updated_at')
    except Exception:
        # A rate snapshot read failure should not hide already cached predictions.
        logger.exception('讀取 worker 資費 SQLite 失敗；使用預測快取中的資費值')
    return jsonify(payload)


@app.route('/api/funding/evaluations')
def api_funding_evaluations():
    payload = _get_funding_cache('evaluations')
    return (jsonify(payload), 200) if payload is not None else (
        _cache_not_ready_response()
    )


@app.route('/api/funding/history')
def api_funding_history():
    symbol = request.args.get('symbol', 'BTCUSDT').strip().upper()
    payload = _get_funding_cache(f'history:{symbol}')
    return (jsonify(payload), 200) if payload is not None else (
        _cache_not_ready_response()
    )


@app.route('/api/rates')
def api_rates():
    return jsonify(get_snapshot())


@app.route('/api/upload_data', methods=['POST'])
def upload_data():
    if request.headers.get('X-Api-Key', '') != API_SECRET:
        return jsonify({'error': 'unauthorized'}), 401

    try:
        # 判斷是否為壓縮資料
        if request.headers.get('Content-Encoding') == 'gzip':
            raw_data = zlib.decompress(request.get_data())
            payload = json.loads(raw_data)
        else:
            payload = request.get_json(force=True, silent=True)

        if not isinstance(payload, dict):
            return jsonify({'error': 'bad content'}), 400
        count = replace_snapshot(
            payload.get('data', []),
            payload.get('updated_at', '?'),
            payload.get('exchange_stats', {}),
        )
        return jsonify({'ok': True, 'count': count})
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        logger.error(f"處理上傳資料失敗: {e}")
        return jsonify({'error': str(e)}), 500


@app.route('/api/ai/chat', methods=['POST'])
def ai_chat():
    """Analyze a question using the latest phone-uploaded SQLite snapshot."""
    payload = request.get_json(silent=True) or {}
    question = payload.get('message')
    if not isinstance(question, str) or not question.strip():
        return jsonify({'error': 'message 必須是非空字串'}), 400
    raw_history = payload.get('history', [])
    history = []
    if isinstance(raw_history, list):
        for item in raw_history[-8:]:
            if not isinstance(item, dict) or item.get('role') not in {'user', 'assistant'}:
                continue
            text = item.get('text')
            if isinstance(text, str) and text.strip():
                history.append({'role': item['role'], 'text': text.strip()[:1000]})

    now = time.monotonic()
    with _ai_rate_lock:
        while _ai_request_times and now - _ai_request_times[0] >= 60:
            _ai_request_times.popleft()
        if len(_ai_request_times) >= AI_CHAT_LIMIT_PER_MINUTE:
            return jsonify({
                'error': 'AI 聊天請求較頻繁，請稍等一分鐘再試。',
                'retry_after': 60,
            }), 429
        _ai_request_times.append(now)

    if not _ai_slots.acquire(blocking=False):
        return jsonify({'error': '目前 AI 請求較多，請稍後再試。'}), 503
    try:
        from ai_agent import run_agent
        return jsonify(run_agent(question.strip()[:4000], history))
    except RuntimeError as exc:
        status = 503 if 'GEMINI_API_KEY' in str(exc) else 502
        logger.warning('AI agent unavailable: %s', exc)
        return jsonify({'error': str(exc)}), status
    except Exception as exc:
        error_text = str(exc).upper()
        if 'RESOURCE_EXHAUSTED' in error_text or '429' in error_text:
            logger.warning('Gemini rate limit reached: %s', exc)
            return jsonify({
                'error': 'Gemini 免費額度或速率限制已達上限，請稍後再試；可至 Google AI Studio 查看此專案的 Rate Limit。',
            }), 429
        if '503' in error_text or 'SERVICE UNAVAILABLE' in error_text:
            logger.warning('Gemini temporarily unavailable: %s', exc)
            return jsonify({
                'error': 'Gemini 目前暫時忙碌，請稍後再試。',
            }), 503
        logger.exception('AI request failed')
        return jsonify({'error': 'AI 分析暫時失敗，請稍後再試。'}), 502
    finally:
        _ai_slots.release()


# Populate an ephemeral Render cache after process start without delaying startup
# or the first HTTP response. Existing cache data remains readable during refresh.

@app.route('/api/funding/debug-stack')
def debug_stack():
    import sys, traceback
    names = {t.ident: t.name for t in threading.enumerate()}
    text = '\n'.join(
        f'=== {names.get(ident, ident)} ===\n' + ''.join(traceback.format_stack(frame))
        for ident, frame in sys._current_frames().items()
    )
    return text, 200, {'Content-Type': 'text/plain; charset=utf-8'}

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
