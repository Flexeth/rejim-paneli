#!/usr/bin/env python3
"""BTC rejim paneli: veriyi toplar, göstergeleri hesaplar, site/data/data.json'a yazar.

Yalnızca Python standart kütüphanesi kullanılır (pip kurulumu gerekmez).
Bir kaynak hata verirse diğerleri yine çalışır; o göstergenin önceki verisi korunur.
"""
import base64
import csv
import datetime as dt
import io
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.error
import urllib.request
from html.parser import HTMLParser

import forecast as FC  # aynı klasördeki olasılık motoru
import narrative as NR  # sade anlatım (TR/EN)

TODAY = dt.datetime.now(dt.timezone.utc).date()
START = dt.date(2018, 1, 1)  # iki tam BTC döngüsü: testler için uzun geçmiş
DATES = [(START + dt.timedelta(days=i)).isoformat() for i in range((TODAY - START).days + 1)]
UA = {"User-Agent": "Mozilla/5.0 (compatible; btc-rejim-paneli/1.0)"}
BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
           "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-GB,en;q=0.9"}
VELO_KEY = os.environ.get("VELO_API_KEY", "").strip()
DEAD = set()  # yanıt vermeyen sunucular: tekrar tekrar beklememek için atlanır
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "site", "data", "data.json")
errors = []


# ---------------------------------------------------------------- yardımcılar
def clean(url):
    return re.sub(r"(api_key=)[^&]+", r"\1***", url)[:110]


def get(url, tries=2, headers=None):
    host = urllib.parse.urlsplit(url).netloc
    if host in DEAD:
        raise RuntimeError(f"{host} yanıt vermiyor, atlandı")
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=headers or UA)
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 401, 403, 404, 451):
                break  # tekrar denemek işe yaramaz
            time.sleep(3)
        except Exception as e:  # noqa: BLE001  (zaman aşımı, bağlantı hatası)
            last = e
            if i == tries - 1:
                DEAD.add(host)
            time.sleep(3)
    raise RuntimeError(f"{clean(url)} -> {last}")


def getj(url):
    return json.loads(get(url))


def day(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).date().isoformat()


def ms(d):
    return int(dt.datetime.combine(d, dt.time(), dt.timezone.utc).timestamp() * 1000)


def safe(name, fn):
    try:
        r = fn()
        print(f"OK   {name}")
        return r
    except Exception as e:  # noqa: BLE001
        errors.append(f"{name}: {e}")
        print(f"HATA {name}: {e}", file=sys.stderr)
        return None


# ---------------------------------------------------------------- kaynaklar
# ---------------------------------------------------------------- resmi ABD kaynakları (kamu malı)
TREAS = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
         "{y}/all?type={t}&field_tdr_date_value={y}&page&_format=csv")


def treasury(kind, cols):
    """ABD Hazinesi günlük getiri eğrisi. kind: daily_treasury_yield_curve | daily_treasury_real_yield_curve"""
    out = {c: {} for c in cols}
    for y in range(START.year, TODAY.year + 1):
        for r in csv.DictReader(io.StringIO(get(TREAS.format(y=y, t=kind)))):
            try:
                d = dt.datetime.strptime(r["Date"], "%m/%d/%Y").date().isoformat()
            except (KeyError, ValueError):
                continue
            for c in cols:
                try:
                    out[c][d] = float(r[c])
                except (KeyError, TypeError, ValueError):
                    pass
    if not all(out.values()):
        raise RuntimeError(f"Hazine {kind}: eksik sütun {[c for c in cols if not out[c]]}")
    return out


def tga():
    """Hazine Genel Hesabı kapanış bakiyesi (milyon $), Daily Treasury Statement."""
    base = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/dts/operating_cash_balance"
    out, page = {}, 1
    while True:
        j = getj(f"{base}?filter=record_date:gte:{START.isoformat()}"
                 "&fields=record_date,account_type,open_today_bal,close_today_bal"
                 f"&page%5Bsize%5D=10000&page%5Bnumber%5D={page}")
        for r in j.get("data", []):
            at = r.get("account_type")
            if at == "Treasury General Account (TGA) Closing Balance":  # Nisan 2022 sonrası biçim
                v = r.get("open_today_bal")
            elif at in ("Treasury General Account (TGA)", "Federal Reserve Account"):  # Nisan 2022 öncesi / Ekim 2021 öncesi
                v = r.get("close_today_bal")
            else:
                continue
            try:
                out[r["record_date"]] = float(v)
            except (TypeError, ValueError):
                pass
        if page >= int(j.get("meta", {}).get("total-pages", 1)):
            break
        page += 1
    if not out:
        raise RuntimeError("TGA: veri yok")
    return out


def rrp():
    """New York Fed ters repo (ON RRP) kabul edilen toplam tutar (milyar $)."""
    out, s = {}, START
    while s <= TODAY:
        e = min(s + dt.timedelta(days=365), TODAY)
        j = getj("https://markets.newyorkfed.org/api/rp/reverserepo/propositions/search.json"
                 f"?startDate={s.isoformat()}&endDate={e.isoformat()}")
        for o in j.get("repo", {}).get("operations", []):
            d, a = o.get("operationDate"), o.get("totalAmtAccepted")
            if d and a is not None:
                out[d] = out.get(d, 0) + a / 1e9
        s = e + dt.timedelta(days=1)
    if not out:
        raise RuntimeError("RRP: veri yok")
    return out


FED = "https://www.federalreserve.gov/datadownload/"


def _ddp(rel, pkg, pattern, lastobs):
    txt = get(f"{FED}Output.aspx?rel={rel}&series={pkg}&lastobs={lastobs}&from=&to="
              "&filetype=csv&label=include&layout=seriescolumn&type=package")
    rows = list(csv.reader(io.StringIO(txt)))
    if not rows:
        raise RuntimeError("boş yanıt")
    i = next(k for k, x in enumerate(rows[0]) if re.search(pattern, x))
    first = next(n for n, r in enumerate(rows) if r and r[0] == "Time Period") + 1
    out = {}
    for r in rows[first:]:
        try:
            out[r[0]] = float(r[i])
        except (IndexError, ValueError):
            pass  # "ND" = veri yok
    if not out:
        raise RuntimeError("seri boş")
    return out


def fed_series(rel, pkg, pattern, lastobs):
    """Fed Data Download Program. Paket kimliği değişirse Choose sayfasından yenisini bulur."""
    try:
        return _ddp(rel, pkg, pattern, lastobs)
    except (RuntimeError, StopIteration):
        pass
    for h in dict.fromkeys(re.findall(r"series=([0-9a-f]{32})", get(f"{FED}Choose.aspx?rel={rel}"))):
        try:
            return _ddp(rel, h, pattern, lastobs)
        except (RuntimeError, StopIteration):
            time.sleep(1)
    raise RuntimeError(f"Fed {rel}: '{pattern}' serisi bulunamadı")


def fed_assets():  # milyon $, haftalık (FRED WALCL ile aynı seri)
    return fed_series("H41", "ccfdc0c8cb86be87af324da79a6f8826",
                      r"Total assets \(Less eliminations from consolidation\): Wednesday level", 500)


def dollar_index():  # Geniş dolar endeksi, günlük (FRED DTWEXBGS ile aynı seri)
    return fed_series("H10", "122e3bcb627e8e53f1bf72a1a09cfb81", r"Broad Dollar Index -- Nominal, Daily", 2400)


def yahoo(sym, query):
    err = None
    for host in ("query1", "query2"):
        try:
            j = getj(f"https://{host}.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?{query}")
            r = j["chart"]["result"][0]
            closes = r["indicators"]["quote"][0]["close"]
            return {t: c for t, c in zip(r["timestamp"], closes) if c is not None}
        except Exception as e:  # noqa: BLE001
            err = e
    raise RuntimeError(f"Yahoo {sym}: {err}")


def last_friday(y, m):
    nxt = dt.date(y + (m == 12), m % 12 + 1, 1)
    d = nxt - dt.timedelta(days=1)
    while d.weekday() != 4:
        d -= dt.timedelta(days=1)
    return d


def days_to_expiry(d):
    """CME BTC vadelileri ayın son cuması sona erer. Ön ayın vadesine kalan gün."""
    e = last_friday(d.year, d.month)
    if e <= d:
        y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
        e = last_friday(y, m)
    return (e - d).days


def _basis_from(fut, spot, raw, ann, only_new=False):
    best = {}
    for t in fut.keys() & spot.keys():
        k = day(t)
        if k not in best or t > best[k]:
            best[k] = t
    for k, t in best.items():
        if only_new and k in raw:
            continue
        p = (fut[t] / spot[t] - 1) * 100
        raw[k] = p
        dte = days_to_expiry(dt.date.fromisoformat(k))
        if dte >= 14:  # vadeye çok yakınken yıllıklandırma gürültüyü büyütür
            ann[k] = p * 365 / dte


def cme_basis():
    """Ön ay CME vadeli (BTC=F) / spot (BTC-USD).
    Son 2 yıl: aynı saatteki kapanışlar. Öncesi: günlük kapanışlar (birkaç saatlik zaman farkı içerir)."""
    raw, ann = {}, {}
    now = int(time.time())
    try:
        q = f"period1={now - 729 * 86400}&period2={now}&interval=1h"
        _basis_from(yahoo("BTC=F", q), yahoo("BTC-USD", q), raw, ann)
    except RuntimeError:
        pass
    q = f"period1={int(dt.datetime(2017, 12, 1, tzinfo=dt.timezone.utc).timestamp())}&period2={now}&interval=1d"
    norm = lambda dct: {int(dt.datetime.fromisoformat(day(t)).replace(tzinfo=dt.timezone.utc).timestamp()): v
                        for t, v in dct.items()}
    _basis_from(norm(yahoo("BTC=F", q)), norm(yahoo("BTC-USD", q)), raw, ann, only_new=True)
    if not raw:
        raise RuntimeError("CME/spot eşleşen veri yok")
    return raw, ann


# ---------------------------------------------------------------- CFTC (kamu malı)
def cot():
    """CFTC Traders in Financial Futures: CME Bitcoin (5 BTC'lik kontrat) kategorilere göre net pozisyon, BTC cinsinden."""
    url = ("https://publicreporting.cftc.gov/resource/gpe5-46if.json?cftc_contract_market_code=133741"
           "&$select=report_date_as_yyyy_mm_dd,lev_money_positions_long,lev_money_positions_short,"
           "asset_mgr_positions_long,asset_mgr_positions_short,dealer_positions_long_all,dealer_positions_short_all,"
           "open_interest_all&$order=report_date_as_yyyy_mm_dd&$limit=5000")
    out = {"lev": {}, "am": {}, "dealer": {}, "oi": {}}
    for r in getj(url.replace(" ", "%20").replace("$", "%24")):
        try:
            k = r["report_date_as_yyyy_mm_dd"][:10]
            out["lev"][k] = (float(r["lev_money_positions_long"]) - float(r["lev_money_positions_short"])) * 5
            out["am"][k] = (float(r["asset_mgr_positions_long"]) - float(r["asset_mgr_positions_short"])) * 5
            out["dealer"][k] = (float(r["dealer_positions_long_all"]) - float(r["dealer_positions_short_all"])) * 5
            out["oi"][k] = float(r["open_interest_all"]) * 5
        except (KeyError, TypeError, ValueError):
            pass
    if not out["lev"]:
        raise RuntimeError("CFTC: veri yok")
    return out


# ---------------------------------------------------------------- Velo (isteğe bağlı, ücretli API anahtarı)
MCODES = "FGHJKMNQUVXZ"


def velo_get(path, **params):
    auth = base64.b64encode(f"api:{VELO_KEY}".encode()).decode()
    url = "https://api.velo.xyz/api/v1/" + path + "?" + urllib.parse.urlencode(params)
    return list(csv.DictReader(io.StringIO(get(url, headers={**UA, "Authorization": "Basic " + auth}))))


def velo_expiry(rec):
    for k, v in rec.items():
        if k and v and any(w in k.lower() for w in ("expir", "delivery", "maturity")):
            try:
                x = float(v)
                return dt.datetime.fromtimestamp(x / 1000 if x > 1e11 else x, dt.timezone.utc).date()
            except ValueError:
                try:
                    return dt.date.fromisoformat(v[:10])
                except ValueError:
                    pass
    m = re.search(r"([FGHJKMNQUVXZ])(\d{1,2})$", (rec.get("product") or "").upper())
    if m:
        yr = int(m.group(2))
        yr = 2020 + yr if yr < 10 else 2000 + yr
        return last_friday(yr, MCODES.index(m.group(1)) + 1)
    return None


def velo_hourly(kind, exchange, product, begin, end, hour=20):
    """Saatlik close_price; her gün için saat 20:00 UTC'de başlayan mumun kapanışı (21:00 UTC, CME açıkken)."""
    out, b = {}, begin
    while b < end:
        e = min(b + 60 * 86400000, end)
        for r in velo_get("rows", type=kind, exchanges=exchange, products=product,
                          columns="close_price", begin=b, end=e, resolution=60):
            try:
                t = int(float(r["time"]) / 1000)
                if dt.datetime.fromtimestamp(t, dt.timezone.utc).hour == hour and r.get("close_price"):
                    out[day(t)] = float(r["close_price"])
            except (KeyError, ValueError):
                pass
        b = e
        time.sleep(0.15)
    return out


def coinbase_hourly_at(hour=20, days=730):
    out = {}
    end = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    stop = end - dt.timedelta(days=days)
    while end > stop:
        st = end - dt.timedelta(hours=299)
        rows = getj("https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=3600"
                    f"&start={st.strftime('%Y-%m-%dT%H:%M:%SZ')}&end={end.strftime('%Y-%m-%dT%H:%M:%SZ')}")
        for r in rows:
            if dt.datetime.fromtimestamp(r[0], dt.timezone.utc).hour == hour:
                out[day(r[0])] = float(r[4])
        end = st
        time.sleep(0.2)
    return out


def velo_cme_basis():
    """Velo'nun tanımıyla aynı: ön ay CME vadelisi / Coinbase spot. Her iş günü 21:00 UTC fiyatları."""
    lst = velo_get("futures", delisted=1)
    print("  Velo futures sütunları:", list(lst[0].keys()) if lst else "boş")
    cme = [r for r in lst if "cme" in (r.get("exchange") or "").lower() and (r.get("coin") or "").upper() == "BTC"]
    con = [(r["product"], r["exchange"], velo_expiry(r)) for r in cme]
    con = sorted([c for c in con if c[2] and c[2] >= TODAY - dt.timedelta(days=730)], key=lambda c: c[2])
    print("  Velo CME BTC kontratları:", [(p, str(e)) for p, _, e in con][:30])
    if not con:
        raise RuntimeError(f"Velo: CME BTC kontratı bulunamadı ({len(cme)} CME satırı)")
    fut = {}
    for prod, exch, exp in con:
        b = ms(max(TODAY - dt.timedelta(days=730), exp - dt.timedelta(days=100)))
        e = ms(min(exp, TODAY) + dt.timedelta(days=1))
        if b < e:
            fut[prod] = velo_hourly("futures", exch, prod, b, e)
    spot = coinbase_hourly_at()
    raw, ann = {}, {}
    for k, sp in spot.items():
        d = dt.date.fromisoformat(k)
        if d.weekday() >= 5:
            continue
        for prod, _, exp in con:  # vadesine en az 7 gün kalan en yakın kontrat = "ön ay"
            dte = (exp - d).days
            if dte >= 14 and k in fut.get(prod, {}):
                raw[k] = (fut[prod][k] / sp - 1) * 100
                ann[k] = raw[k] * 365 / dte
                break
    if not raw:
        raise RuntimeError("Velo: CME ve Coinbase fiyatları eşleşmedi")
    return raw, ann


def velo_basis_3m():
    """Velo'nun borsalar geneli 3 ay sabit vadeli yıllık bazı (vade uyumu için 3A bonoyla birebir)."""
    out = {}
    b, end = ms(TODAY - dt.timedelta(days=730)), ms(TODAY + dt.timedelta(days=1))
    while b < end:
        e = min(b + 400 * 86400000, end)
        for r in velo_get("rows", type="futures", coins="BTC", exchanges="", columns="3m_basis_ann",
                          begin=b, end=e, resolution=1440):
            try:
                out[day(int(float(r["time"]) / 1000))] = float(r["3m_basis_ann"])
            except (KeyError, ValueError):
                pass
        b = e
    if not out:
        raise RuntimeError("Velo 3m_basis_ann boş")
    vals = sorted(abs(v) for v in out.values())
    if vals[len(vals) // 2] < 1:  # oran olarak geldiyse yüzdeye çevir
        out = {k: v * 100 for k, v in out.items()}
    return out


# ---------------------------------------------------------------- Farside ETF akışları
class _Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.row is not None and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)


def num(txt):
    t = (txt or "").replace(",", "").replace("$", "").strip()
    if t in ("", "-", "–", "—"):
        return None
    neg = t.startswith("(") and t.endswith(")")
    try:
        v = float(t.strip("()"))
    except ValueError:
        return None
    return -v if neg else v


def farside():
    """Spot BTC ETF günlük net akışları (milyon $), Farside Investors tablosunun 'Total' sütunu."""
    html = None
    for url in ("https://farside.co.uk/bitcoin-etf-flow-all-data/", "https://farside.co.uk/btc/"):
        try:
            html = get(url, headers=BROWSER)
            break
        except Exception as e:  # noqa: BLE001
            err = e
    if html is None:
        raise RuntimeError(f"Farside: {err}")
    p = _Tables()
    p.feed(html)
    out = {}
    for r in p.rows:
        if len(r) < 3:
            continue
        try:
            d = dt.datetime.strptime(r[0], "%d %b %Y").date()
        except ValueError:
            continue
        v = num(r[-1])
        if v is not None:
            out[d.isoformat()] = v
    if not out:
        raise RuntimeError("Farside: tabloda tarihli satır bulunamadı (sayfa yapısı değişmiş ya da erişim engellenmiş olabilir)")
    return out


DERIBIT = "https://www.deribit.com/api/v2/public/"


def deribit_funding():
    acc = {}
    end = ms(TODAY + dt.timedelta(days=1))
    s = ms(dt.date(2019, 5, 1))  # BTC-PERPETUAL funding geçmişi
    while s < end:
        e = min(s + 30 * 86400000, end)
        j = getj(f"{DERIBIT}get_funding_rate_history?instrument_name=BTC-PERPETUAL&start_timestamp={s}&end_timestamp={e}")
        for x in j["result"]:
            if x.get("interest_8h") is not None:
                acc.setdefault(day(x["timestamp"] / 1000), []).append(x["interest_8h"])
        s = e
    # 8 saatlik oran -> yıllık %
    return {k: sum(v) / len(v) * 3 * 365 * 100 for k, v in acc.items()}


def deribit_dvol():
    out = {}
    end = ms(TODAY + dt.timedelta(days=1))
    start = ms(START)
    for _ in range(30):
        r = getj(f"{DERIBIT}get_volatility_index_data?currency=BTC&start_timestamp={start}&end_timestamp={end}&resolution=1D")["result"]
        for row in r["data"]:
            out[day(row[0] / 1000)] = row[4]
        if not r.get("continuation") or r["continuation"] >= end:
            break
        end = r["continuation"]
    return out


def stablecoins():
    out = {}
    for x in getj("https://stablecoins.llama.fi/stablecoincharts/all"):
        v = (x.get("totalCirculatingUSD") or {}).get("peggedUSD")
        if v:
            out[day(int(x["date"]))] = v / 1e9  # milyar $
    return out


def coinmetrics():
    url = ("https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=btc"
           f"&metrics=PriceUSD,CapMrktCurUSD,CapMVRVCur&frequency=1d&start_time={START.isoformat()}&page_size=10000")
    res = {"PriceUSD": {}, "CapMrktCurUSD": {}, "CapMVRVCur": {}}
    while url:
        j = getj(url)
        for x in j["data"]:
            for name, dct in res.items():
                if x.get(name) is not None:
                    dct[x["time"][:10]] = float(x[name])
        url = j.get("next_page_url")
    return res


# ---------------------------------------------------------------- seri işlemleri
def ffill(dct, limit=10):
    out, last, age = [], None, 0
    for d in DATES:
        if dct and d in dct:
            last, age = dct[d], 0
        else:
            age += 1
        out.append(last if last is not None and age <= limit else None)
    return out


def op(f, *ls):
    out = []
    for vs in zip(*ls):
        if any(v is None for v in vs):
            out.append(None)
        else:
            try:
                out.append(f(*vs))
            except ZeroDivisionError:
                out.append(None)
    return out


def shift(l, n):
    return [None] * n + l[:-n]


def pct_change(l, n):
    return op(lambda a, b: (a / b - 1) * 100, l, shift(l, n))


def zscore(l, win=730, minn=180):
    out = []
    for i, v in enumerate(l):
        if v is None:
            out.append(None)
            continue
        w = [x for x in l[max(0, i - win + 1):i + 1] if x is not None]
        if len(w) < minn:
            out.append(None)
            continue
        m = sum(w) / len(w)
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / len(w))
        out.append(max(-3.0, min(3.0, (v - m) / sd)) if sd > 0 else 0.0)
    return out


def pct_rank(l, win=730, minn=180):
    """Kayan 2 yıllık yüzdelik sıra (0-100), yalnızca geçmiş veriyle."""
    out = []
    for i, v in enumerate(l):
        if v is None:
            out.append(None)
            continue
        w = [x for x in l[max(0, i - win + 1):i + 1] if x is not None]
        out.append(round(100 * sum(1 for x in w if x <= v) / len(w), 1) if len(w) >= minn else None)
    return out


def regime_stats(score, btc):
    """Skor bölgelerine göre BTC'nin sonraki 30/90 günlük getirisi (haftalık örnekleme)."""
    groups = [("Ters rüzgâr", lambda v: v < -0.5), ("Nötr", lambda v: -0.5 <= v <= 0.5), ("Destekleyici", lambda v: v > 0.5)]
    total = sum(1 for v in score if v is not None)
    out = []
    for name, test in groups:
        days, r = 0, {30: [], 90: []}
        for i, v in enumerate(score):
            if v is None or not test(v):
                continue
            days += 1
            if i % 7:
                continue
            for h in (30, 90):
                if i + h < len(btc) and btc[i] and btc[i + h]:
                    r[h].append(math.log(btc[i + h] / btc[i]))
        st = {"name": name, "share": round(100 * days / total) if total else 0}
        for h in (30, 90):
            a = r[h]
            st[f"r{h}"] = round(100 * (math.exp(sum(a) / len(a)) - 1), 1) if a else None
            st[f"hit{h}"] = round(100 * sum(1 for x in a if x > 0) / len(a)) if a else None
            st[f"n{h}"] = len(a)
        out.append(st)
    return out


def composite(parts):
    zs = [(zscore(l), s) for l, s in parts if any(v is not None for v in l)]
    need = max(2, (len(zs) + 1) // 2)
    out = []
    for i in range(len(DATES)):
        vals = [z[i] * s for z, s in zs if z[i] is not None]
        out.append(sum(vals) / len(vals) if len(vals) >= need else None)
    return out


def rnd(l):
    return [None if v is None or (isinstance(v, float) and not math.isfinite(v)) else round(v, 4) for v in l]


# ---------------------------------------------------------------- gösterge tanımları
META = {
    "curve":      dict(label="ABD getiri eğrisi (10Y − 3A)", unit="puan", src="ABD Hazinesi: günlük getiri eğrisi",
                       desc="Negatif = ters eğri. Tersten pozitife dönüş tarihsel olarak faiz indirimi ve resesyon dönemlerine denk gelir."),
    "basis_ann":  dict(label="CME BTC primi (yıllık)", unit="%", src="Yahoo Finance: BTC=F, BTC-USD",
                       desc="Ön ay CME vadeli ile spot arasındaki fark, vadeye kalan güne göre yıllıklandırılmış. Kurumsal talebi ve kaldıraç iştahını gösterir."),
    "basis_raw":  dict(label="CME BTC primi (ham)", unit="%", src="Yahoo Finance: BTC=F, BTC-USD",
                       desc="Vadeli / spot − 1, yıllıklandırılmamış."),
    "basis_3y":   dict(label="CME primi − ABD 3Y getirisi", unit="puan", src="CME primi, ABD Hazinesi 3Y",
                       desc="Cash-and-carry getirisinin tahvil getirisini ne kadar aştığı. Grafikte vadeye daha uygun olan 3 aylık karşılaştırma da çizilir."),
    "basis_3m":   dict(label="CME primi − ABD 3A getirisi", unit="puan", src="CME primi, ABD Hazinesi 3A",
                       desc="Vade uyumlu karşılaştırma: ön ay vadeli ile 3 aylık hazine bonosu."),
    "basis_cm3":  dict(label="BTC 3 ay sabit vadeli baz (Velo)", unit="%", src="Velo: 3m_basis_ann",
                       desc="Borsalar geneli, 3 aya interpole edilmiş yıllık baz."),
    "basis_cm3_3m": dict(label="3 aylık baz − ABD 3A getirisi", unit="puan", src="Velo, ABD Hazinesi 3A",
                       desc="Vadeleri birebir eşleşen karşılaştırma: 3 ay sabit vadeli kripto bazı ile 3 aylık hazine bonosu."),
    "etf":        dict(label="Spot BTC ETF günlük net akış", unit="mn $", src="Farside Investors",
                       desc="ABD spot Bitcoin ETF'lerinin toplam günlük net akışı."),
    "etf_5d":     dict(label="Spot BTC ETF akışı (5 iş günü toplamı)", unit="mn $", src="Farside Investors",
                       desc="Son 5 işlem gününün net akış toplamı. Pozitif = ETF'lere net para girişi, ABD kurumsal spot talebi."),
    "etf_cum":    dict(label="Spot BTC ETF kümülatif akış", unit="mlr $", src="Farside Investors",
                       desc="ETF'lerin başlangıcından bu yana toplam net giriş (seçilen pencerede)."),
    "cot_lev":    dict(label="CME hedge fon net pozisyonu (COT)", unit="BTC", src="CFTC Traders in Financial Futures, CME Bitcoin",
                       desc="Kaldıraçlı fonların CME'deki net pozisyonu (long − short), haftalık. Büyük net short genelde spot ETF + vadeli short'lu baz işlemini gösterir; daralması baz işlemlerinin çözüldüğüne işaret eder."),
    "cot_am":     dict(label="CME varlık yöneticileri net pozisyonu", unit="BTC", src="CFTC Traders in Financial Futures, CME Bitcoin",
                       desc="Varlık yöneticilerinin (fonlar, ETF'ler) CME'deki net pozisyonu, haftalık."),
    "cot_lev_oi": dict(label="Hedge fon net pozisyonu / açık pozisyon", unit="%", src="CFTC Traders in Financial Futures, CME Bitcoin",
                       desc="Kaldıraçlı fonların net pozisyonunun toplam açık pozisyona oranı. Piyasa büyüklüğünden bağımsız karşılaştırma sağlar."),
    "stable":     dict(label="Stablecoin arzı", unit="mlr $", src="DefiLlama",
                       desc="USD'ye endeksli tüm stablecoin'lerin toplam dolaşımı."),
    "stable_mom": dict(label="Stablecoin arzı (30 günlük değişim)", unit="%", src="DefiLlama",
                       desc="Kripto ekosistemine giren yeni dolar likiditesi. Pozitif ve hızlanan = yeni para girişi."),
    "netliq":     dict(label="Fed net likiditesi", unit="trilyon $", src="Fed H.4.1, ABD Hazinesi (TGA), New York Fed (RRP)",
                       desc="Fed bilançosu − Hazine Genel Hesabı (TGA) − ters repo. Piyasadaki dolar likiditesinin yaygın bir ölçüsü."),
    "netliq_13w": dict(label="Net likidite (13 haftalık değişim)", unit="mlr $", src="Fed H.4.1, ABD Hazinesi, New York Fed",
                       desc="Net likiditenin son 91 gündeki değişimi."),
    "real10":     dict(label="10Y reel faiz (TIPS)", unit="%", src="ABD Hazinesi: günlük reel getiri eğrisi",
                       desc="Enflasyondan arındırılmış 10 yıllık getiri. Yüksek reel faiz, getirisiz varlıklar için ters rüzgâr."),
    "real10_3m":  dict(label="10Y reel faiz (3 aylık değişim)", unit="puan", src="ABD Hazinesi: günlük reel getiri eğrisi",
                       desc="Reel faizin son 91 gündeki değişimi. Testlerde reel faizin seviyesi değil, değişimi BTC getirileriyle tutarlı ilişki gösterdi: yükselen reel faiz ters rüzgâr."),
    "usd":        dict(label="Geniş dolar endeksi", unit="", src="Fed H.10",
                       desc="Fed'in ticaret ağırlıklı geniş dolar endeksi (DXY'ye benzer, daha geniş sepet)."),
    "usd_3m":     dict(label="Dolar endeksi (3 aylık değişim)", unit="%", src="Fed H.10",
                       desc="Güçlenen dolar küresel likiditeyi sıkılaştırır."),
    "funding":    dict(label="Perp funding (Deribit, yıllık)", unit="%", src="Deribit: BTC-PERPETUAL",
                       desc="Sürekli vadelilerde long'ların short'lara ödediği oran, günlük ortalama, yıllıklandırılmış. Yüksek = kalabalık long."),
    "dvol":       dict(label="DVOL (BTC opsiyon volatilitesi)", unit="", src="Deribit",
                       desc="30 günlük ima edilen volatilite endeksi (BTC'nin VIX'i)."),
    "ssr":        dict(label="Stablecoin arz oranı (SSR)", unit="x", src="CoinMetrics, DefiLlama",
                       desc="BTC piyasa değeri / stablecoin arzı. Düşük SSR = BTC'ye göre kenarda bekleyen dolar fazla."),
    "mvrv":       dict(label="MVRV", unit="x", src="CoinMetrics (community)",
                       desc="Piyasa değeri / gerçekleşmiş değer. Tarihsel olarak 1'in altı dip, 3'ün üstü aşırı ısınma bölgesi."),
    "p_up90":     dict(label="90 günlük yükseliş olasılığı (geçmiş test)", unit="%", src="debidelta olasılık motoru",
                       desc="Her hafta, yalnızca o güne kadar sonucu belli olmuş veriyle hesaplanan 90 günlük yükseliş olasılığı (ileri yürüyen test). 50'nin üstü, benzer likidite koşullarının geçmişte yükselişle sonuçlandığını gösterir."),
    "btc":        dict(label="BTC fiyatı", unit="$", src="CoinMetrics (community)", desc=""),
    "score_liq":  dict(label="Likidite rüzgârı", unit="z", src="Bileşik: Fed, Hazine, New York Fed",
                       desc="Dolar endeksi değişimi (−), reel faiz değişimi (−) ve net likidite değişimi (+); her biri kendi son 2 yılına göre z-skoru, eşit ağırlık. 2018-2026 testinde BTC'nin sonraki 90 günlük getirisiyle sıra korelasyonu 0,41; iki döngüde de aynı yönde."),
}
META_EN = {
    "curve": ("US yield curve (10Y − 3M)", "pt", "Negative means an inverted curve. Turns from inverted to positive have historically coincided with rate cuts and recessions."),
    "basis_ann": ("CME BTC basis (annualised)", "%", "Gap between front-month CME futures and spot, annualised by days to expiry. A gauge of institutional demand and appetite for leverage."),
    "basis_raw": ("CME BTC basis (raw)", "%", "Futures / spot − 1, not annualised."),
    "basis_3y": ("CME basis − US 3Y yield", "pt", "How far the cash-and-carry return exceeds the Treasury yield."),
    "basis_3m": ("CME basis − US 3M yield", "pt", "Maturity-matched comparison: front-month futures against the 3-month bill."),
    "basis_cm3": ("BTC 3-month constant-maturity basis (Velo)", "%", "Annualised basis interpolated to three months across venues."),
    "basis_cm3_3m": ("3-month basis − US 3M yield", "pt", "Exactly maturity-matched: 3-month crypto basis against the 3-month bill."),
    "etf": ("US spot BTC ETF daily net flow", "$m", "Total daily net flow into US spot Bitcoin ETFs."),
    "etf_5d": ("Spot BTC ETF flow (5 trading days)", "$m", "Sum of net flows over the last five trading days. Positive means net inflows, i.e. US institutional spot demand."),
    "etf_cum": ("Spot BTC ETF cumulative flow", "$bn", "Total net inflow since launch."),
    "cot_lev": ("CME hedge fund net position (COT)", "BTC", "Leveraged funds' net position on CME (long − short), weekly. A large net short usually reflects spot ETF + short futures basis trades."),
    "cot_am": ("CME asset manager net position", "BTC", "Asset managers' net position on CME, weekly."),
    "cot_lev_oi": ("Hedge fund net position / open interest", "%", "Leveraged funds' net position as a share of total open interest."),
    "stable": ("Stablecoin supply", "$bn", "Total circulating supply of USD-pegged stablecoins."),
    "stable_mom": ("Stablecoin supply (30-day change)", "%", "New dollar liquidity entering crypto. Shown as context; not part of the score."),
    "netliq": ("Fed net liquidity", "$tn", "Fed balance sheet − Treasury General Account − reverse repo. A widely used gauge of dollar liquidity."),
    "netliq_13w": ("Net liquidity (13-week change)", "$bn", "Change in net liquidity over the last 91 days."),
    "real10": ("10Y real yield (TIPS)", "%", "Inflation-adjusted 10-year yield. High real yields are a headwind for non-yielding assets."),
    "real10_3m": ("10Y real yield (3-month change)", "pt", "Change in the real yield over 91 days. In our tests the change, not the level, related consistently to BTC returns."),
    "usd": ("Broad dollar index", "", "The Fed's trade-weighted broad dollar index (similar to DXY, wider basket)."),
    "usd_3m": ("Dollar index (3-month change)", "%", "A stronger dollar tightens global liquidity."),
    "funding": ("Perp funding (Deribit, annualised)", "%", "Rate paid by longs to shorts on perpetual futures. High means crowded longs."),
    "dvol": ("DVOL (BTC options volatility)", "", "30-day implied volatility index (Bitcoin's VIX)."),
    "ssr": ("Stablecoin supply ratio (SSR)", "x", "BTC market cap / stablecoin supply. Low SSR means more dry powder relative to BTC."),
    "mvrv": ("MVRV", "x", "Market value / realised value. Historically below 1 has marked bottoms, above 3 overheating."),
    "p_up90": ("90-day probability of a rise (past test)", "%", "90-day probability of a rise, recomputed each week using only data available at the time (walk-forward test)."),
    "btc": ("BTC price", "$", ""),
    "score_liq": ("Liquidity wind", "z", "Dollar index change (−), real yield change (−) and net liquidity change (+); each a z-score against its own past two years, equally weighted."),
}
LIQ_PARTS = [("usd_3m", -1), ("real10_3m", -1), ("netliq_13w", 1)]
# Önceden kaydedilmiş rakip modeller (bkz. site/data/ledger/onkayit-v0.2-aday.json). Tanımı değiştirmeyin.
CHALLENGERS = {"v0.2-aday": [("usd_3m", -1), ("real10_3m", -1)]}
POS_KEYS = ["basis_ann", "funding", "cot_lev_oi", "etf_5d", "mvrv"]  # konumlanma paneli: yön sinyali değil, kalabalık ölçüsü


def main():
    nom = safe("Hazine getiri eğrisi", lambda: treasury("daily_treasury_yield_curve", ["3 Mo", "3 Yr", "10 Yr"])) \
        or {"3 Mo": {}, "3 Yr": {}, "10 Yr": {}}
    real = safe("Hazine reel getiri", lambda: treasury("daily_treasury_real_yield_curve", ["10 YR"])) or {"10 YR": {}}
    assets = safe("Fed H.4.1 bilanço", fed_assets) or {}
    tga_d = safe("Hazine TGA", tga) or {}
    rrp_d = safe("New York Fed RRP", rrp) or {}
    usd_d = safe("Fed H.10 dolar endeksi", dollar_index) or {}

    cme, basis_src = None, "Yahoo Finance: BTC=F, BTC-USD"
    if VELO_KEY:
        cme = safe("CME primi (Velo)", velo_cme_basis)
        if cme:
            basis_src = "Velo (CME ön ay) + Coinbase spot, 21:00 UTC"
    if not cme:
        cme = safe("CME primi (Yahoo)", cme_basis) or ({}, {})
    for k in ("basis_ann", "basis_raw"):
        META[k]["src"] = basis_src
    cm3 = safe("Velo 3 ay bazı", velo_basis_3m) if VELO_KEY else None
    etf = safe("Farside ETF akışları", farside) or {}
    cftc = safe("CFTC COT", cot) or {"lev": {}, "am": {}, "dealer": {}, "oi": {}}
    fund = safe("Deribit funding", deribit_funding) or {}
    dvol = safe("Deribit DVOL", deribit_dvol) or {}
    stab = safe("DefiLlama stablecoin", stablecoins) or {}
    cm = safe("CoinMetrics", coinmetrics) or {"PriceUSD": {}, "CapMrktCurUSD": {}, "CapMVRVCur": {}}

    S = {}
    d10, d3m, d3y = ffill(nom["10 Yr"]), ffill(nom["3 Mo"]), ffill(nom["3 Yr"])
    S["curve"] = op(lambda a, b: a - b, d10, d3m)
    S["basis_raw"] = ffill(cme[0], 4)
    S["basis_ann"] = ffill(cme[1], 14)
    S["basis_3y"] = op(lambda a, b: a - b, S["basis_ann"], d3y)
    S["basis_3m"] = op(lambda a, b: a - b, S["basis_ann"], d3m)
    if cm3:
        S["basis_cm3"] = ffill(cm3, 3)
        S["basis_cm3_3m"] = op(lambda a, b: a - b, S["basis_cm3"], d3m)
    S["etf"] = [etf.get(d) for d in DATES]
    tr = [(i, v) for i, v in enumerate(S["etf"]) if v is not None]
    S["etf_5d"] = [None] * len(DATES)
    for j in range(4, len(tr)):
        S["etf_5d"][tr[j][0]] = sum(v for _, v in tr[j - 4:j + 1])
    S["etf_5d"] = ffill({d: v for d, v in zip(DATES, S["etf_5d"]) if v is not None}, 4)
    cum, c = [], None
    for v in S["etf"]:
        if v is not None:
            c = (c or 0) + v / 1000
        cum.append(c)
    S["etf_cum"] = cum
    S["cot_lev"] = ffill(cftc["lev"], 10)
    S["cot_am"] = ffill(cftc["am"], 10)
    S["cot_lev_oi"] = op(lambda a, b: a / b * 100, S["cot_lev"], ffill(cftc["oi"], 10))
    S["stable"] = ffill(stab, 3)
    S["stable_mom"] = pct_change(S["stable"], 30)
    # RRP işlem yapılmayan günlerde 0 sayılır (resmi seride kayıt yok demek, bakiye 0)
    rrp_full = {d: rrp_d.get(d, 0.0) for d in tga_d} if rrp_d else {}  # TGA kaydı olan her iş günü
    walcl, tga_s, rrp_s = ffill(assets, 10), ffill(tga_d, 5), ffill(rrp_full, 5)
    S["netliq"] = op(lambda w, t, r: w / 1e6 - t / 1e6 - r / 1e3, walcl, tga_s, rrp_s)  # trilyon $ (varlık, TGA: milyon $; RRP: milyar $)
    S["netliq_13w"] = op(lambda a, b: (a - b) * 1000, S["netliq"], shift(S["netliq"], 91))  # milyar $
    S["real10"] = ffill(real["10 YR"])
    S["real10_3m"] = op(lambda a, b: a - b, S["real10"], shift(S["real10"], 91))
    S["usd"] = ffill(usd_d)
    S["usd_3m"] = pct_change(S["usd"], 91)
    S["funding"] = ffill(fund, 2)
    S["dvol"] = ffill(dvol, 2)
    S["btc"] = ffill(cm["PriceUSD"], 3)
    cap = ffill(cm["CapMrktCurUSD"], 3)
    S["ssr"] = op(lambda c, s: c / (s * 1e9), cap, S["stable"])
    S["mvrv"] = ffill(cm["CapMVRVCur"], 3)

    # Kaynak çökerse önceki çalıştırmanın verisini koru
    prev, prev_json = {}, {}
    if os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as f:
                p = json.load(f)
            prev_json = p
            for k, vals in p.get("series", {}).items():
                prev[k] = dict(zip(p["dates"], vals))
        except Exception:  # noqa: BLE001
            pass
    for k in list(S):
        if all(v is None for v in S[k]) and k in prev:
            S[k] = [prev[k].get(d) for d in DATES]
            errors.append(f"{k}: güncel veri alınamadı, önceki veri kullanıldı")

    S["score_liq"] = composite([(S[k], s) for k, s in LIQ_PARTS])
    # --- olasılık motoru, geçmiş testi ve tahmin defteri
    fc, bt, ledger_new = {}, {}, []
    challengers = {}
    valid = [i for i, v in enumerate(S["score_liq"]) if v is not None]
    ledger = prev_json.get("ledger", [])
    if valid and any(v for v in S["btc"]):
        t = valid[-1]
        for h in FC.HORIZONS:
            f = FC.predict(S["score_liq"], FC.fwd_returns(S["btc"], h), FC.past_returns(S["btc"], h), t, h)
            if f:
                fc[str(h)] = {"date": DATES[t], **f}
            b = FC.backtest(S["score_liq"], S["btc"], DATES, h)
            if b:
                ser = b.pop("series")
                bt[str(h)] = b
                if h == 90:
                    S["p_up90"] = ffill({d: 100 * p for d, p, _ in ser}, 7)
        btc_by_date = {d: v for d, v in zip(DATES, S["btc"]) if v}
        dhash = FC.data_hash(DATES[t], S["score_liq"], S["btc"], t)
        ledger, ledger_new = FC.update_ledger(ledger, DATES[t], list(fc.values()), btc_by_date, dhash)
        # Günlük kayıt dosyası: bir kez yazılır, asla değiştirilmez; iş akışı OpenTimestamps ile damgalar.
        if ledger_new:
            day_file = os.path.join(os.path.dirname(OUT), "ledger", f"{DATES[t]}.json")
            if not os.path.exists(day_file):
                os.makedirs(os.path.dirname(day_file), exist_ok=True)
                with open(day_file, "w", encoding="utf-8") as f:
                    json.dump(ledger_new, f, ensure_ascii=False, sort_keys=True, indent=1)
        # --- önceden kaydedilmiş rakip modeller: aynı motor, farklı skor; ayrı defter
        prev_ch = prev_json.get("challengers", {}) or {}
        for name, cparts in CHALLENGERS.items():
            try:
                sc = composite([(S[k], s) for k, s in cparts])
                if sc[t] is None:
                    continue
                cfc, cbt = {}, {}
                for h in FC.HORIZONS:
                    f = FC.predict(sc, FC.fwd_returns(S["btc"], h), FC.past_returns(S["btc"], h), t, h)
                    if f:
                        cfc[str(h)] = {"date": DATES[t], **f, "model": name}
                    b = FC.backtest(sc, S["btc"], DATES, h)
                    if b:
                        b.pop("series", None); cbt[str(h)] = b
                cled, cnew = FC.update_challenger_ledger((prev_ch.get(name) or {}).get("ledger", []), DATES[t],
                                                         list(cfc.values()), btc_by_date,
                                                         FC.data_hash(DATES[t], sc, S["btc"], t), name)
                if cnew:
                    cfile = os.path.join(os.path.dirname(OUT), "ledger", f"{DATES[t]}.{name}.json")
                    if not os.path.exists(cfile):
                        with open(cfile, "w", encoding="utf-8") as f:
                            json.dump(cnew, f, ensure_ascii=False, sort_keys=True, indent=1)
                challengers[name] = {"parts": cparts, "forecast": cfc, "backtest": cbt, "ledger": cled,
                                     "ledger_summary": FC.live_summary(cled)}
            except Exception as e:  # noqa: BLE001  (rakip model ana modeli durdurmasın)
                errors.append(f"Rakip model {name}: {e}")
    else:
        errors.append("Olasılık motoru: skor ya da BTC fiyatı yok, tahmin üretilmedi")
    Z = {k: rnd(zscore(S[k])) for k, _ in LIQ_PARTS}
    pos_now = {}
    for k in POS_KEYS:
        pr = [v for v in pct_rank(S[k]) if v is not None]
        if pr:
            pos_now[k] = pr[-1]

    data = {
        "updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
        "dates": DATES,
        "series": {k: rnd(v) for k, v in S.items()},
        "z": Z,
        "meta": META,
        "parts": {"score_liq": LIQ_PARTS},
        "liq_stats": regime_stats(S["score_liq"], S["btc"]),
        "pos_pct": pos_now,
        "forecast": fc,
        "backtest": bt,
        "ledger": ledger,
        "ledger_summary": FC.live_summary(ledger),
        "model": FC.MODEL,
        "challengers": challengers,
        "evidence": FC.component_evidence(S, LIQ_PARTS + [("score_liq", 1)], S["btc"], DATES, 90),
        "meta_en": {k: {"label": a, "unit": b, "desc": c} for k, (a, b, c) in META_EN.items()},
        "errors": errors,
    }
    try:
        data["summary"] = NR.build(data)
    except Exception as e:  # noqa: BLE001  (anlatım hatası veriyi durdurmasın)
        errors.append(f"Özet üretilemedi: {e}")
    try:
        with open(os.path.join(ROOT, "site", "content", "explainers.json"), encoding="utf-8") as f:
            data["explain"] = json.load(f)
    except Exception:  # noqa: BLE001
        pass
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Yazıldı: {OUT} ({os.path.getsize(OUT) // 1024} KB), {len(errors)} uyarı")


if __name__ == "__main__":
    main()
