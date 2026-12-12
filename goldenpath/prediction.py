"""Speed prediction: simulated history, historical baseline, neighbour-aware GBM."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import scipy.sparse as sp
from sklearn.ensemble import HistGradientBoostingRegressor

IST = timedelta(hours=5, minutes=30)
HORIZONS = (0, 15, 30, 45, 60)
HW_CODE = {"motorway": 0, "trunk": 1, "primary": 2, "secondary": 3, "tertiary": 4}
FEATURES = ["ratio_recent", "up_ratio", "down_ratio", "base_ratio", "hour_sin", "hour_cos",
            "weekday", "horizon_min", "rain_mm_h", "hw_code", "n_samples"]


def _ist(ts):
    """tz-aware UTC DatetimeIndex -> (IST fractional hour, IST integer hour, weekday flag)."""
    ist = pd.DatetimeIndex(ts) + IST
    return ist.hour.values + ist.minute.values / 60, ist.hour.values, (ist.day_of_week.values < 5).astype(int)


def _segments(G):
    """Edge arrays in a fixed order: ids, free-flow kph, highway codes, u, v."""
    e = list(G.edges(keys=True, data=True))
    ids = np.array([d["segment_id"] for _, _, _, d in e])
    ff = np.array([d["free_flow_kph"] for *_, d in e], float)
    hw = np.array([HW_CODE.get(str(d["highway"]).replace("_link", ""), 5) for *_, d in e])
    return ids, ff, hw, [u for u, _, _, _ in e], [v for _, v, _, _ in e]


def _adjacency(u, v):
    """Sparse 0/1 matrices (S,S): up[i,j]=1 if edge j ends at u_i; down[i,j]=1 if edge j starts at v_i."""
    ends, starts = {}, {}
    for j, (a, b) in enumerate(zip(u, v)):
        starts.setdefault(a, []).append(j)
        ends.setdefault(b, []).append(j)

    def mat(nodes, lookup):
        pairs = [(i, j) for i, n in enumerate(nodes) for j in lookup.get(n, [])]
        r, c = (np.array(pairs).T if pairs else np.zeros((2, 0), int))
        return sp.csr_matrix((np.ones(len(r)), (r, c)), shape=(len(u), len(u)))
    return mat(u, ends), mat(v, starts)


def _nbr_mean(A, R):
    """Mean of R (K,S) over each segment's neighbours in A, ignoring NaN; NaN if none."""
    ok = ~np.isnan(R)
    num = A @ np.where(ok, R, 0).T
    den = A @ ok.T.astype(float)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 0, num / den, np.nan).T


def simulate_history(G, days=14, step_min=15, seed=0):
    """SIMULATED traffic history (NOT real data) for demos/tests.

    Rush-hour dips (IST 8-11, 17-21), weekday effect, rain slowdown, and spatially
    correlated congestion (AR(1) noise smoothed over neighbouring segments). Ends today 00:00 UTC.
    """
    rng = np.random.default_rng(seed)
    ids, ff, hw, u, v = _segments(G)
    S, T = len(ids), int(days * 24 * 60 / step_min)
    end = pd.Timestamp(datetime.now(timezone.utc)).normalize()
    times = end - pd.to_timedelta(np.arange(T, 0, -1) * step_min, unit="min")
    hr, _, wk = _ist(times)
    dip = 0.45 * np.exp(-((hr - 9.5) / 1.3) ** 2) + 0.5 * np.exp(-((hr - 19) / 1.6) ** 2)
    dip = dip * np.where(wk == 1, 1.0, 0.5)
    sens = rng.uniform(0.6, 1.4, S)
    # shared rain episodes
    r = np.zeros(T)
    for t in range(1, T):
        r[t] = 0.97 * r[t - 1] + rng.normal(0, 0.25)
    rain = np.maximum(0, r - 1.0) * 6
    # spatially correlated AR(1) congestion
    up, down = _adjacency(u, v)
    A = (up + down).tocsr()
    deg = np.maximum(np.asarray(A.sum(1)).ravel(), 1)
    z = np.zeros((T, S))
    for t in range(1, T):
        z[t] = 0.9 * z[t - 1] + rng.normal(0, 0.5, S)
    for _ in range(2):
        z = 0.5 * z + 0.5 * (A @ z.T).T / deg
    ratio = (1 - sens[None] * dip[:, None]) * (1 - np.minimum(0.35, 0.04 * rain))[:, None] \
        * np.exp(-0.3 * np.maximum(z, 0)) + rng.normal(0, 0.03, (T, S))
    ratio = np.clip(ratio, 0.05, 1.05)
    n = rng.poisson(rng.lognormal(1.0, 0.5, S)[None], (T, S))
    ti, si = np.nonzero(n > 0)
    return pd.DataFrame({"segment_id": ids[si], "timestamp": times[ti], "speed_kph": ratio[ti, si] * ff[si],
                         "n_samples": n[ti, si], "rain_mm_h": rain[ti]})


class HistoricalBaseline:
    """Mean speed by segment x IST hour x weekday flag; fallback segment mean, then free-flow."""

    def fit(self, df, free_flow=None):
        _, h, wk = _ist(df["timestamp"])
        d = df.assign(b=wk * 24 + h)
        self.cell = d.groupby(["segment_id", "b"])["speed_kph"].mean().unstack().reindex(columns=range(48))
        self.seg_mean = d.groupby("segment_id")["speed_kph"].mean()
        self.ff = free_flow or {}
        self.default = float(df["speed_kph"].quantile(0.95))  # used when free-flow is unknown
        return self

    def predict(self, segment_ids, at):
        ids = pd.Index(segment_ids)
        _, h, wk = _ist(pd.DatetimeIndex([pd.Timestamp(at)]).tz_localize("UTC") if pd.Timestamp(at).tzinfo is None
                        else pd.DatetimeIndex([pd.Timestamp(at).tz_convert("UTC")]))
        out = self.cell[wk[0] * 24 + h[0]].reindex(ids).to_numpy(float)
        out = np.where(np.isnan(out), self.seg_mean.reindex(ids).to_numpy(float), out)
        ff = np.array([self.ff.get(s, self.default) for s in ids], float)
        return np.where(np.isnan(out), ff, out)

    def predict_matrix(self, ids, times):
        """(len(times), len(ids)) baseline speeds, same fallbacks, for batch feature building."""
        _, h, wk = _ist(times)
        cell = self.cell.reindex(ids).to_numpy(float)  # (S,48)
        m = cell[:, wk * 24 + h].T
        sm = self.seg_mean.reindex(ids).to_numpy(float)[None]
        m = np.where(np.isnan(m), sm, m)
        ff = np.array([self.ff.get(s, self.default) for s in ids], float)[None]
        return np.where(np.isnan(m), ff, m)


def congestion_level(speed, free_flow, confidence):
    """CONTRACTS.md rule: confidence<0.3 grey; ratio >=.75 green, >=.5 yellow, >=.3 orange, else red."""
    if confidence < 0.3:
        return "grey"
    r = speed / free_flow
    return "green" if r >= 0.75 else "yellow" if r >= 0.5 else "orange" if r >= 0.3 else "red"


class GraphPredictor:
    """Gradient boosting on own + upstream/downstream neighbour speed ratios (no GNN)."""

    def __init__(self, seed=0):
        self.seed = seed
        self.model = HistGradientBoostingRegressor(max_iter=150, learning_rate=0.1, random_state=seed)

    def _setup(self, G):
        self.G = G
        self.ids, self.ff, self.hw, u, v = _segments(G)
        self.up, self.down = _adjacency(u, v)  # neighbour lists, computed once per graph
        self.pos = {s: i for i, s in enumerate(self.ids)}

    def _prep(self, df):
        """History -> ratio matrix R (T,S) with NaN gaps, n_samples N, per-step rain, times, step."""
        ts = df["timestamp"]
        step = ts.drop_duplicates().sort_values().diff().median()
        t0 = ts.min()
        T = int((ts.max() - t0) / step) + 1
        ti = ((ts - t0) / step).round().astype(int).to_numpy()
        si = df["segment_id"].map(self.pos).to_numpy()
        ok = ~pd.isna(si)
        ti, si = ti[ok], si[ok].astype(int)
        R, N = np.full((T, len(self.ids)), np.nan), np.zeros((T, len(self.ids)))
        R[ti, si] = (df["speed_kph"].to_numpy()[ok] / self.ff[si])
        N[ti, si] = df["n_samples"].to_numpy()[ok]
        rain = np.zeros(T)
        rr = df.groupby(((ts - t0) / step).round().astype(int))["rain_mm_h"].mean()
        rain[rr.index.to_numpy()] = rr.to_numpy()
        return R, N, rain, t0 + step * np.arange(T), step

    def _feats(self, rec, n, base_ratio, rain, tgt_times, h):
        """Feature matrix for K time rows x S segments (rec/n/base_ratio are (K,S); rain,tgt_times (K,))."""
        K, S = rec.shape
        hr, _, wk = _ist(tgt_times)
        cols = [rec, _nbr_mean(self.up, rec), _nbr_mean(self.down, rec), base_ratio,
                np.repeat(np.sin(2 * np.pi * hr / 24)[:, None], S, 1), np.repeat(np.cos(2 * np.pi * hr / 24)[:, None], S, 1),
                np.repeat(wk[:, None], S, 1), np.full((K, S), h), np.repeat(rain[:, None], S, 1),
                np.repeat(self.hw[None], K, 0), n]
        return np.stack([c.ravel() for c in cols], 1)

    def _samples(self, R, N, rain, times, step, a, b, cap, drop, rng):
        """Rows whose target index lies in [a,b): returns X, y(ratio), baseline ratio, segment idx, h."""
        Bm = self.base.predict_matrix(self.ids, times) / self.ff[None]
        T, S = R.shape
        Xs, ys, bs, hs, ss = [], [], [], [], []
        n_h = len(HORIZONS)
        for h in HORIZONS:
            k = int(round(h * 60 / step.total_seconds()))
            t = np.arange(max(a - k, 0), min(b - k, T - k))
            t = t[:: max(1, int(np.ceil(len(t) * S * n_h / cap)))]
            if not len(t):
                continue
            rec, n = R[t].copy(), N[t].copy()
            if drop:
                m = rng.random(rec.shape) < drop
                rec[m], n[m] = np.nan, 0
            y = R[t + k]
            X = self._feats(rec, n, Bm[t + k], rain[t + k], times[t + k], h)
            keep = ~np.isnan(y.ravel())
            Xs.append(X[keep]); ys.append(y.ravel()[keep]); bs.append(Bm[t + k].ravel()[keep])
            ss.append(np.tile(np.arange(S), len(t))[keep]); hs.append(np.full(keep.sum(), h))
        return np.vstack(Xs), np.concatenate(ys), np.concatenate(bs), np.concatenate(ss)

    def fit(self, G, history_df, cap=400_000):
        self._setup(G)
        self.base = HistoricalBaseline().fit(history_df, dict(zip(self.ids, self.ff)))
        R, N, rain, times, step = self._prep(history_df)
        X, y, _, _ = self._samples(R, N, rain, times, step, 0, len(R), cap, 0.15, np.random.default_rng(self.seed))
        self.model.fit(X, y)
        return self

    def predict(self, G, recent_df, now, horizon_min=0, rain_mm_h=0.0):
        if G is not self.G:
            self._setup(G)
        now = pd.Timestamp(now)
        now = now.tz_localize("UTC") if now.tzinfo is None else now.tz_convert("UTC")
        S = len(self.ids)
        rec, n, age = np.full((1, S), np.nan), np.zeros((1, S)), np.full(S, np.inf)
        if recent_df is not None and len(recent_df):
            d = recent_df[recent_df["timestamp"] <= now].sort_values("timestamp").groupby("segment_id").last()
            d = d[d.index.isin(self.pos)]
            i = d.index.map(self.pos).to_numpy(int)
            rec[0, i] = d["speed_kph"].to_numpy() / self.ff[i]
            n[0, i] = d["n_samples"].to_numpy()
            age[i] = (now - d["timestamp"]).dt.total_seconds().to_numpy() / 60
        tgt = pd.DatetimeIndex([now + timedelta(minutes=horizon_min)])
        base = self.base.predict_matrix(self.ids, tgt) / self.ff[None]
        X = self._feats(rec, n, base, np.array([float(rain_mm_h)]), tgt, horizon_min)
        speed = np.clip(self.model.predict(X), 0.02, 1.1) * self.ff
        # confidence = 0.2 (baseline only) if no recent obs, else 0.2 + 0.8*min(1,n_samples/3)*exp(-age_min/30);
        # then x(1 - 0.3*horizon/60) since far horizons are less certain.
        cov = np.minimum(1, n[0] / 3) * np.exp(-np.where(np.isinf(age), 0, age) / 30)
        conf = np.where(np.isinf(age), 0.2, 0.2 + 0.8 * cov) * (1 - 0.3 * min(horizon_min, 60) / 60)
        return pd.DataFrame({"segment_id": self.ids, "speed_kph": speed, "free_flow_kph": self.ff,
                             "confidence": conf,
                             "level": [congestion_level(s, f, c) for s, f, c in zip(speed, self.ff, conf)]})


def evaluate(G, history_df, holdout_days=2):
    """Train on all but last `holdout_days`; MAE/RMSE (kph) of baseline vs model on held-out observations."""
    cut = history_df["timestamp"].max() - pd.Timedelta(days=holdout_days)
    m = GraphPredictor().fit(G, history_df[history_df["timestamp"] <= cut])
    R, N, rain, times, step = m._prep(history_df)
    a = int(np.searchsorted(times, cut, side="right"))
    X, y, b, s = m._samples(R, N, rain, times, step, a, len(R), 300_000, 0, np.random.default_rng(1))
    ff = m.ff[s]
    err = {"baseline": (b - y) * ff, "model": (np.clip(m.model.predict(X), 0.02, 1.1) - y) * ff}
    out = {k: {"mae_kph": float(np.abs(e).mean()), "rmse_kph": float(np.sqrt((e ** 2).mean()))} for k, e in err.items()}
    out["n_test"] = int(len(y))
    return out
