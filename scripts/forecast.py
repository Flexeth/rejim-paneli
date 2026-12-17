"""debidelta olasılık motoru (model v0.1) ve tahmin defteri.

Model: likidite skoruna koşullu analog/çekirdek yöntemi. Bugünkü skora yakın skorlu geçmiş günler,
yakınlıkla ağırlıklandırılır; o günlerden sonra gerçekleşen getirilerin ağırlıklı dağılımı tahmindir.
Yalnızca tahmin gününde sonucu belli olmuş gözlemler kullanılır. Az benzer gözlem varsa koşulsuz
dağılıma doğru büzülür.

Rakipler (her tahminle birlikte kaydedilir):
  - koşulsuz: geçmişteki bütün dönemlerin dağılımı;
  - momentum: son h gündeki getiri yönü aynı olan geçmiş dönemlerin dağılımı.

Çıktı: yükseliş olasılığı ve üç getiri dilimi (geçmiş dağılımın alt/orta/üst üçte biri).
Ölçütler: yükseliş için Brier skoru, üç sıralı dilim için Ranked Probability Score (RPS).
"""
import hashlib
import json
import math
import random

MODEL = "v0.1"
BW = 0.5          # skor benzerliği bant genişliği (z birimi)
SHRINK = 8.0      # koşulsuz dağılıma çekme gücü (≈ bağımsız gözlem)
MIN_TRAIN = 365   # tahmine başlamak için gereken en az sonuçlanmış gün
HORIZONS = (30, 90)


def fwd_returns(btc, h):
    return [math.log(btc[i + h] / btc[i]) if i + h < len(btc) and btc[i] and btc[i + h] else None
            for i in range(len(btc))]


def past_returns(btc, h):
    return [math.log(btc[i] / btc[i - h]) if i - h >= 0 and btc[i] and btc[i - h] else None
            for i in range(len(btc))]


def wquantile(vals, ws, q):
    pairs = sorted(zip(vals, ws)); tot = sum(ws); acc = 0.0
    for v, w in pairs:
        acc += w
        if acc >= q * tot:
            return v
    return pairs[-1][0]


def pct(r):
    return round(100 * (math.exp(r) - 1), 1)


def bin_probs(xs, ws, c1, c2):
    tot = sum(ws) or 1.0
    lo = sum(w for x, w in zip(xs, ws) if x < c1) / tot
    hi = sum(w for x, w in zip(xs, ws) if x >= c2) / tot
    return [lo, 1 - lo - hi, hi]


def rps(p, k):
    """Sıralı 3 dilim için Ranked Probability Score; k = gerçekleşen dilim (0, 1, 2). Düşük = iyi."""
    cp, co, s = 0.0, 0.0, 0.0
    for j in range(2):
        cp += p[j]; co += 1.0 if k == j else 0.0
        s += (cp - co) ** 2
    return s / 2


def predict(score, rets, past, t, h):
    """t günündeki tahmin (model + rakipler); yalnızca i + h <= t olan gözlemler."""
    s0 = score[t]
    if s0 is None:
        return None
    xs, ws, base, mom = [], [], [], []
    m0 = past[t]
    for i in range(0, t - h + 1):
        r, s = rets[i], score[i]
        if r is None:
            continue
        base.append(r)
        if m0 is not None and past[i] is not None and (past[i] > 0) == (m0 > 0):
            mom.append(r)
        if s is not None:
            xs.append(r); ws.append(math.exp(-0.5 * ((s - s0) / BW) ** 2))
    if len(base) < MIN_TRAIN or not xs:
        return None
    sw = sum(ws); sw2 = sum(w * w for w in ws)
    n_eff = (sw * sw / sw2) / (h / 7) if sw2 else 0.0      # örtüşen getiriler için kaba düzeltme
    k = n_eff / (n_eff + SHRINK)
    sb = sorted(base); c1, c2 = sb[len(sb) // 3], sb[2 * len(sb) // 3]
    ones = [1.0] * len(base)
    b_bins = bin_probs(base, ones, c1, c2)
    m_bins = [k * a + (1 - k) * b for a, b in zip(bin_probs(xs, ws, c1, c2), b_bins)]
    mo_bins = bin_probs(mom, [1.0] * len(mom), c1, c2) if len(mom) >= 100 else b_bins
    up = lambda vals, wts: sum(w for x, w in zip(vals, wts) if x > 0) / sum(wts)
    base_up = up(base, ones)
    p_up = k * up(xs, ws) + (1 - k) * base_up
    mom_up = up(mom, [1.0] * len(mom)) if len(mom) >= 100 else base_up
    def thr(cond):
        raw = sum(w for x, w in zip(xs, ws) if cond(x)) / sw
        b = sum(1 for x in base if cond(x)) / len(base)
        return k * raw + (1 - k) * b, b
    p_u20, b_u20 = thr(lambda x: x > math.log(1.2))
    p_d20, b_d20 = thr(lambda x: x < math.log(0.8))
    r3 = lambda v: [round(x, 3) for x in v]
    return {"model": MODEL, "h": h, "score": round(s0, 3),
            "p_up": round(p_up, 3), "base_up": round(base_up, 3), "mom_up": round(mom_up, 3),
            "mom_sign": None if m0 is None else (1 if m0 > 0 else -1),
            "cuts": [pct(c1), pct(c2)], "p_bins": r3(m_bins), "base_bins": r3(b_bins), "mom_bins": r3(mo_bins),
            "p_up20": round(p_u20, 3), "base_up20": round(b_u20, 3),
            "p_down20": round(p_d20, 3), "base_down20": round(b_d20, 3),
            "q10": pct(wquantile(xs, ws, .10)), "q25": pct(wquantile(xs, ws, .25)), "q50": pct(wquantile(xs, ws, .50)),
            "q75": pct(wquantile(xs, ws, .75)), "q90": pct(wquantile(xs, ws, .90)), "n_eff": round(n_eff, 1)}


def outcome_bin(ret_pct, cuts):
    return 0 if ret_pct < cuts[0] else 2 if ret_pct >= cuts[1] else 1


def scores_for(f, ret_pct):
    up = 1.0 if ret_pct > 0 else 0.0
    k = outcome_bin(ret_pct, f["cuts"])
    return {"brier": round((f["p_up"] - up) ** 2, 4), "brier_base": round((f["base_up"] - up) ** 2, 4),
            "brier_mom": round((f["mom_up"] - up) ** 2, 4),
            "rps": round(rps(f["p_bins"], k), 4), "rps_base": round(rps(f["base_bins"], k), 4),
            "rps_mom": round(rps(f["mom_bins"], k), 4), "bin": k}


def summarize(rows):
    """rows: scores_for çıktıları. Ortalama skorlar ve rakiplere karşı beceri (1 − model/rakip)."""
    if not rows:
        return None
    m = lambda key: sum(r[key] for r in rows) / len(rows)
    out = {"n": len(rows)}
    for key in ("brier", "brier_base", "brier_mom", "rps", "rps_base", "rps_mom"):
        out[key] = round(m(key), 4)
    sk = lambda a, b: round(1 - out[a] / out[b], 3) if out[b] else None
    out.update(skill_brier_base=sk("brier", "brier_base"), skill_brier_mom=sk("brier", "brier_mom"),
               skill_rps_base=sk("rps", "rps_base"), skill_rps_mom=sk("rps", "rps_mom"))
    return out


def backtest(score, btc, dates, h, step=7):
    rets, past = fwd_returns(btc, h), past_returns(btc, h)
    rows = []
    for t in range(0, len(dates), step):
        if rets[t] is None:
            continue
        f = predict(score, rets, past, t, h)
        if f is None:
            continue
        r = pct(rets[t])
        rows.append((dates[t], f, r, scores_for(f, r)))
    if not rows:
        return None
    sc = [x[3] for x in rows]
    half = len(rows) // 2
    out = {"h": h, "start": rows[0][0], "end": rows[-1][0], **summarize(sc),
           "first_half": summarize(sc[:half]), "second_half": summarize(sc[half:])}
    bins = [(0, .35), (.35, .45), (.45, .55), (.55, .65), (.65, 1.01)]
    out["calib"] = []
    for lo, hi in bins:
        sel = [(f["p_up"], 1 if r > 0 else 0) for _, f, r, _ in rows if lo <= f["p_up"] < hi]
        if sel:
            out["calib"].append({"lo": lo, "hi": min(hi, 1), "pred": round(sum(p for p, _ in sel) / len(sel), 3),
                                 "obs": round(sum(o for _, o in sel) / len(sel), 3), "n": len(sel)})
    out["band_coverage"] = round(sum(1 for _, f, r, _ in rows if f["q10"] <= r <= f["q90"]) / len(rows), 3)
    out["n_independent"] = max(1, round(len(rows) * step / h))
    out["skill_ci"] = skill_ci(sc, h, step)
    out["series"] = [[d, f["p_up"], f["base_up"]] for d, f, _, _ in rows]
    return out



def skill_ci(rows, h, step=7, reps=2000, seed=20261217):
    """Blok bootstrap ile beceri (1 − model/koşulsuz) için %90 güven aralığı.
    Örtüşen pencereler yüzünden gözlemler h/step uzunluğunda bloklar hâlinde yeniden örneklenir."""
    n = len(rows); blk = max(1, round(h / step))
    if n < 3 * blk:
        return None
    rnd = random.Random(seed); out = {}
    for a, b in (("brier", "brier_base"), ("rps", "rps_base")):
        sk = []
        for _ in range(reps):
            sa = sb = 0.0; k = 0
            while k < n:
                s0 = rnd.randrange(0, n - blk + 1)
                for r in rows[s0:s0 + blk]:
                    if k >= n:
                        break
                    sa += r[a]; sb += r[b]; k += 1
            sk.append(1 - sa / sb if sb else 0.0)
        sk.sort()
        out[a] = {"lo": round(sk[int(0.05 * reps)], 3), "hi": round(sk[int(0.95 * reps) - 1], 3),
                  "p_le0": round(sum(1 for x in sk if x <= 0) / reps, 3)}
    return out

def data_hash(date, score, btc, t):
    """Tahmine giren veri kesitinin özeti: o güne kadarki skor ve BTC fiyatı serisi."""
    payload = json.dumps({"date": date, "score": [None if v is None else round(v, 4) for v in score[:t + 1]],
                          "btc": [None if v is None else round(v, 2) for v in btc[:t + 1]]}, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def update_ledger(prev, today, forecasts, btc_by_date, dhash):
    """Her gün ve ufuk için en fazla bir kayıt; geçmiş kayıtların tahmin alanları asla değişmez,
    yalnızca vadesi gelince sonuç alanları eklenir. Döner: (defter, bugün eklenen kayıtlar)."""
    import datetime as dt
    led = list(prev or [])
    have = {(e["date"], e["h"]) for e in led}
    new = []
    for f in forecasts:
        if f and (today, f["h"]) not in have:
            e = {"date": today, "data_sha256": dhash, "btc0": btc_by_date.get(today), **f}
            e["due"] = (dt.date.fromisoformat(today) + dt.timedelta(days=f["h"])).isoformat()
            led.append(e); new.append(e)
    for e in led:
        if e.get("resolved") or not e.get("btc0"):
            continue
        p1 = btc_by_date.get(e["due"])
        if p1:
            r = round(100 * (p1 / e["btc0"] - 1), 1)
            e.update({"resolved": True, "btc1": p1, "ret": r, "up": r > 0,
                      "in_band": e["q10"] <= r <= e["q90"], **scores_for(e, r)})
    return led, new


def live_summary(led):
    out = {}
    for h in HORIZONS:
        rows = [e for e in led if e.get("resolved") and e["h"] == h]
        s = summarize(rows)
        if s:
            s["band_coverage"] = round(sum(1 for e in rows if e["in_band"]) / len(rows), 3)
        out[str(h)] = s
    pend = sorted(e["due"] for e in led if not e.get("resolved"))
    out["first"] = min((e["date"] for e in led), default=None)
    out["next_due"] = pend[0] if pend else None
    out["n_total"] = len(led)
    return out


# ---------------------------------------------------------------- v0.2: kanıt tablosu ve rakip modeller
def _rank(x):
    o = sorted(range(len(x)), key=lambda i: x[i]); r = [0.0] * len(x)
    i = 0
    while i < len(o):
        j = i
        while j + 1 < len(o) and x[o[j + 1]] == x[o[i]]:
            j += 1
        for k in range(i, j + 1):
            r[o[k]] = (i + j) / 2
        i = j + 1
    return r


def spearman(a, b):
    p = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(p) < 60:
        return None, len(p)
    x, y = zip(*p); rx, ry = _rank(list(x)), _rank(list(y)); m = (len(p) - 1) / 2
    num = sum((i - m) * (j - m) for i, j in zip(rx, ry))
    den = (sum((i - m) ** 2 for i in rx) * sum((j - m) ** 2 for j in ry)) ** 0.5
    return (round(num / den, 2) if den else None), len(p)


EVIDENCE_PERIODS = [("2018-2026", 2018, 2100), ("2019-2021", 2019, 2021), ("2022-2023", 2022, 2023), ("2024-", 2024, 2100)]


def component_evidence(series, parts, btc, dates, h=90):
    """Her bileşenin (skora giren yönüyle) sonraki h günlük BTC getirisiyle sıra korelasyonu, dönem dönem."""
    import math
    n = len(dates)
    fwd = [None] * n
    for i in range(n - h):
        a, b = btc[i], btc[i + h]
        if a and b:
            fwd[i] = math.log(b / a)
    rows = []
    for key, sign in parts:
        s = series.get(key) or []
        vals = []
        for _, y0, y1 in EVIDENCE_PERIODS:
            ii = [i for i, d in enumerate(dates) if y0 <= int(d[:4]) <= y1 and i < len(s)]
            r, m = spearman([None if s[i] is None else sign * s[i] for i in ii], [fwd[i] for i in ii])
            vals.append({"r": r, "n": m})
        rows.append({"key": key, "dir": sign, "vals": vals})
    n_all = sum(1 for v in fwd if v is not None)
    return {"h": h, "periods": [p for p, _, _ in EVIDENCE_PERIODS], "rows": rows, "n_independent": n_all // h}


def update_challenger_ledger(prev, today, forecasts, btc_by_date, dhash, model):
    """Rakip modelin defteri: ana defterle aynı kurallar, kendi listesinde."""
    fs = []
    for f in forecasts:
        if f:
            f = dict(f); f["model"] = model; fs.append(f)
    return update_ledger(prev, today, fs, btc_by_date, dhash)
