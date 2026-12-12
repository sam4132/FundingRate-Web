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
import joblib
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger(__name__)

app = Flask(__name__)

from rate_database import get_snapshot, initialize_database, replace_snapshot

initialize_database()
initialize_prediction_database()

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


@app.route('/api/funding/predict', methods=['POST'])
def api_funding_predict():
    """Generate predictions on the server's pinned sklearn version."""
    if request.headers.get('X-Api-Key', '') != API_SECRET:
        return jsonify({'error': 'unauthorized'}), 401
    try:
        from funding_prediction.predictor import generate_predictions

        return jsonify(generate_predictions())
    except Exception:
        logger.exception('Funding Rate 預測產生失敗')
        return jsonify({'error': 'prediction failed'}), 500


@app.route('/api/funding/overview')
def api_funding_overview():
    initialize_prediction_database()
    try:
        bundle, model_label = _funding_model_info()
    except Exception as exc:
        return jsonify({'error': str(exc)}), 503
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
            .where(Prediction.model_run_id == str(bundle['run_id']))
        )
        evaluation = session.get(
            ModelEvaluation,
            (str(bundle['run_id']), model_label, f"{bundle['selected_strategy']}_test"),
        )
        evaluations = session.scalars(
            select(ModelEvaluation)
            .where(
                ModelEvaluation.run_id == str(bundle['run_id']),
                ModelEvaluation.scope.in_(['shared_test', 'per_symbol_test']),
            )
            .order_by(ModelEvaluation.scope, ModelEvaluation.mae)
        ).all()
    return jsonify({
        'tracked_symbols': int(active_count),
        'latest_market_time': int(latest_market_time) if latest_market_time is not None else None,
        'latest_snapshot_time': int(latest_snapshot_time) if latest_snapshot_time is not None else None,
        'latest_prediction_time': int(latest_prediction_time) if latest_prediction_time is not None else None,
        'model_run_id': str(bundle['run_id']),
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
    })


@app.route('/api/funding/predictions')
def api_funding_predictions():
    initialize_prediction_database()
    try:
        bundle, model_label = _funding_model_info()
    except Exception as exc:
        return jsonify({'error': str(exc)}), 503
    with make_prediction_session() as session:
        tracked = {
            row.symbol: int(row.market_cap_rank)
            for row in session.scalars(
                select(TrackedSymbol).where(TrackedSymbol.is_active.is_(True))
            ).all()
        }
        rows = session.scalars(
            select(Prediction)
            .where(
                Prediction.model_run_id == str(bundle['run_id']),
                Prediction.model_name == model_label,
            )
            .order_by(Prediction.prediction_time.desc())
            .limit(max(200, len(tracked) * 48))
        ).all()
    latest_by_symbol = {}
    for row in rows:
        latest_by_symbol.setdefault(row.symbol, row)
    result = [{
        'symbol': row.symbol,
        'market_cap_rank': tracked.get(row.symbol),
        'current_funding_rate': row.current_funding_rate,
        'predicted_funding_rate': float(row.predicted_funding_rate),
        'actual_funding_rate': row.actual_funding_rate,
        'next_funding_time': int(row.target_funding_time),
        'prediction_time': int(row.prediction_time),
        'model_name': row.model_name,
    } for row in latest_by_symbol.values()]
    result.sort(key=lambda item: (item['market_cap_rank'] or 9999, item['symbol']))
    return jsonify({'predictions': result, 'count': len(result)})


@app.route('/api/funding/evaluations')
def api_funding_evaluations():
    initialize_prediction_database()
    try:
        bundle, _ = _funding_model_info()
    except Exception as exc:
        return jsonify({'error': str(exc)}), 503
    with make_prediction_session() as session:
        rows = session.scalars(
            select(ModelEvaluation)
            .where(
                ModelEvaluation.run_id == str(bundle['run_id']),
                ModelEvaluation.scope.in_(['shared_test', 'per_symbol_test']),
            )
            .order_by(ModelEvaluation.scope, ModelEvaluation.mae)
        ).all()
    return jsonify({'evaluations': [{
        'model_name': row.model_name, 'scope': row.scope,
        'mae': float(row.mae), 'rmse': float(row.rmse), 'r2': float(row.r2),
        'median_absolute_error': float(row.median_absolute_error),
        'sample_count': int(row.sample_count),
    } for row in rows]})


@app.route('/api/funding/history')
def api_funding_history():
    symbol = request.args.get('symbol', 'BTCUSDT').strip().upper()
    initialize_prediction_database()
    try:
        bundle, model_label = _funding_model_info()
    except Exception as exc:
        return jsonify({'error': str(exc)}), 503
    with make_prediction_session() as session:
        actual_rows = session.scalars(
            select(FundingHistory)
            .where(FundingHistory.symbol == symbol)
            .order_by(FundingHistory.funding_time.desc())
            .limit(60)
        ).all()
        prediction_rows = session.scalars(
            select(Prediction)
            .where(
                Prediction.symbol == symbol,
                Prediction.model_run_id == str(bundle['run_id']),
                Prediction.model_name == model_label,
            )
            .order_by(Prediction.target_funding_time.desc(), Prediction.prediction_time.desc())
            .limit(300)
        ).all()
    actual = [{
        'time': int(row.funding_time), 'rate': float(row.funding_rate)
    } for row in reversed(actual_rows)]
    by_target = {}
    for row in prediction_rows:
        by_target.setdefault(int(row.target_funding_time), {
            'time': int(row.target_funding_time),
            'predicted': float(row.predicted_funding_rate),
            'actual': float(row.actual_funding_rate) if row.actual_funding_rate is not None else None,
        })
    comparisons = [by_target[key] for key in sorted(by_target)]
    return jsonify({'symbol': symbol, 'actual_funding': actual, 'predicted_vs_actual': comparisons})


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


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
