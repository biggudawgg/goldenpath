import time

import numpy as np
import pytest

from goldenpath.graph import synthetic_graph
from goldenpath.prediction import (GraphPredictor, HistoricalBaseline, congestion_level, evaluate,
                                   simulate_history)


@pytest.fixture(scope="module")
def setup():
    G = synthetic_graph(6)
    return G, simulate_history(G, days=8, seed=1)


def test_congestion_level_thresholds():
    assert congestion_level(75, 100, 1) == "green"
    assert congestion_level(74.9, 100, 1) == "yellow"
    assert congestion_level(50, 100, 1) == "yellow"
    assert congestion_level(49.9, 100, 1) == "orange"
    assert congestion_level(30, 100, 1) == "orange"
    assert congestion_level(29.9, 100, 1) == "red"
    assert congestion_level(90, 100, 0.29) == "grey"


def test_simulated_history_shape(setup):
    G, df = setup
    assert list(df.columns) == ["segment_id", "timestamp", "speed_kph", "n_samples", "rain_mm_h"]
    assert str(df.timestamp.dt.tz) == "UTC"
    assert (df.speed_kph > 0).all()


def test_baseline_and_graph_predictor(setup):
    G, df = setup
    ids = df.segment_id.unique()
    at = df.timestamp.max()
    b = HistoricalBaseline().fit(df).predict(ids, at)
    assert b.shape == (len(ids),) and (b > 0).all()
    assert HistoricalBaseline().fit(df).predict(["nope"], at)[0] > 0  # unknown segment -> fallback
    m = GraphPredictor().fit(G, df)
    recent = df[df.timestamp > at - np.timedelta64(30, "m")]
    t = time.time()
    out = m.predict(G, recent, at, 30, 0.0)
    print("predict seconds", time.time() - t)
    assert list(out.columns) == ["segment_id", "speed_kph", "free_flow_kph", "confidence", "level"]
    assert len(out) == G.number_of_edges()
    assert ((out.speed_kph > 0) & (out.speed_kph <= out.free_flow_kph * 1.1)).all()
    assert out.confidence.between(0, 1).all()
    # no recent data -> still predicts, lower confidence
    cold = m.predict(G, recent.iloc[:0], at, 30, 0.0)
    assert len(cold) == len(out) and cold.confidence.max() < out.confidence.max()


def test_evaluate(setup):
    G, df = setup
    r = evaluate(G, df, holdout_days=2)
    print(r)
    assert set(r) == {"baseline", "model", "n_test"} and r["n_test"] > 0
    assert set(r["model"]) == {"mae_kph", "rmse_kph"}
    assert r["model"]["mae_kph"] <= r["baseline"]["mae_kph"] * 1.1
