from collections import defaultdict
from contextvars import ContextVar
from functools import wraps
from threading import Lock
from time import perf_counter
from weakref import WeakKeyDictionary

from flask import has_app_context
from sqlalchemy import event

from app.extensions import db


_active_measurement = ContextVar("recommendation_engine_measurement", default=None)
_metrics_lock = Lock()
_listener_lock = Lock()
_registered_engines = WeakKeyDictionary()
_metrics = defaultdict(
    lambda: {
        "request_count": 0,
        "recommendations_returned": 0,
        "empty_results": 0,
        "error_count": 0,
        "total_elapsed_ms": 0.0,
        "max_elapsed_ms": 0.0,
        "total_query_count": 0,
        "candidate_pool_total": 0,
        "candidate_pool_max": 0,
        "page_max": 0,
        "page_size_max": 0,
    }
)


def _count_query(*_args, **_kwargs):
    measurement = _active_measurement.get()
    if measurement is not None:
        measurement.query_count += 1


def _attach_query_listener(engine):
    with _listener_lock:
        active_measurements = _registered_engines.get(engine, 0)
        if active_measurements == 0:
            event.listen(engine, "before_cursor_execute", _count_query)
        _registered_engines[engine] = active_measurements + 1


def _detach_query_listener(engine):
    with _listener_lock:
        active_measurements = _registered_engines.get(engine, 0)
        if active_measurements <= 1:
            if active_measurements:
                event.remove(engine, "before_cursor_execute", _count_query)
            _registered_engines.pop(engine, None)
        else:
            _registered_engines[engine] = active_measurements - 1


class EngineMeasurement:
    def __init__(self):
        self.started_at = perf_counter()
        self.query_count = 0
        self.candidate_pool_size = 0
        self.returned_count = 0
        self.page = None
        self.page_size = None
        self.failed = False
        self.empty_result = False


def _record(engine_key, measurement):
    elapsed_ms = (perf_counter() - measurement.started_at) * 1000
    with _metrics_lock:
        values = _metrics[engine_key]
        values["request_count"] += 1
        values["recommendations_returned"] += measurement.returned_count
        values["empty_results"] += int(measurement.empty_result)
        values["error_count"] += int(measurement.failed)
        values["total_elapsed_ms"] += elapsed_ms
        values["max_elapsed_ms"] = max(values["max_elapsed_ms"], elapsed_ms)
        values["total_query_count"] += measurement.query_count
        values["candidate_pool_total"] += measurement.candidate_pool_size
        values["candidate_pool_max"] = max(
            values["candidate_pool_max"],
            measurement.candidate_pool_size,
        )
        values["page_max"] = max(values["page_max"], measurement.page or 0)
        values["page_size_max"] = max(
            values["page_size_max"],
            measurement.page_size or 0,
        )


def instrument_engine(engine_key, *, count_results=True):
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            measurement = EngineMeasurement()
            engine = None
            token = _active_measurement.set(measurement)
            try:
                if has_app_context():
                    engine = db.engine
                    _attach_query_listener(engine)
                result = function(*args, **kwargs)
                if count_results:
                    items = getattr(result, "items", None)
                    if items is None:
                        items = result if isinstance(result, list) else []
                    measurement.returned_count = len(items)
                    measurement.candidate_pool_size = getattr(
                        result,
                        "total",
                        len(items),
                    )
                    measurement.empty_result = not measurement.returned_count
                    measurement.page = getattr(result, "page", kwargs.get("page"))
                    measurement.page_size = getattr(
                        result,
                        "per_page",
                        kwargs.get("per_page"),
                    )
                return result
            except Exception:
                measurement.failed = True
                raise
            finally:
                _active_measurement.reset(token)
                if engine is not None:
                    _detach_query_listener(engine)
                _record(engine_key, measurement)

        return wrapped

    return decorate


def metrics_snapshot():
    with _metrics_lock:
        snapshot = {}
        for engine_key, values in _metrics.items():
            requests = values["request_count"]
            snapshot[engine_key] = {
                **values,
                "average_elapsed_ms": (
                    round(values["total_elapsed_ms"] / requests, 2)
                    if requests
                    else 0.0
                ),
                "average_query_count": (
                    round(values["total_query_count"] / requests, 2)
                    if requests
                    else 0.0
                ),
                "average_candidate_pool_size": (
                    round(values["candidate_pool_total"] / requests, 2)
                    if requests
                    else 0.0
                ),
                "measurement_scope": "this application worker since process start",
            }
        return snapshot


def reset_metrics():
    with _metrics_lock:
        _metrics.clear()

