"""Sade anlatım: veriden kurallarla üretilen panel özetleri (Türkçe ve İngilizce).

Yapay zekâ kullanılmaz; her cümle doğrudan data.json'daki sayılardan kurulur, bu yüzden
yanlış rakam içeremez. Eşikler bilinçli olarak kaba tutuldu: amaç yön ve büyüklük hissi vermek.
"""
import datetime as dt

TR_MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
EN_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def date_txt(iso, lang):
    if not iso:
        return ""
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {(TR_MONTHS if lang == 'tr' else EN_MONTHS)[d.month - 1]} {d.year}"


def num(v, d, lang):
    s = f"{abs(v):,.{d}f}"
    if lang == "tr":
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return ("−" if v < 0 else "") + s


def pct(v, lang, d=0, signed=False):
    """Yüzde: TR '%49', '−%34'; EN '49%', '−34%'."""
    sign = ("+" if v > 0 else "−" if v < 0 else "") if signed else ("−" if v < 0 else "")
    body = num(abs(v), d, lang)
    return f"{sign}%{body}" if lang == "tr" else f"{sign}{body}%"


def regime(v, lang):
    i = 0 if v < -1 else 1 if v < -0.5 else 2 if v <= 0.5 else 3 if v <= 1 else 4
    return (["güçlü ters rüzgâr", "ters rüzgâr", "nötr", "destekleyici", "güçlü destek"] if lang == "tr"
            else ["a strong headwind", "a headwind", "neutral", "supportive", "strongly supportive"])[i]


# Bileşen cümleleri: etki < 0 → skoru aşağı çeker, > 0 → yukarı iter
CLAUSES = {
    "usd_3m":     {"tr": ("dolar son 3 ayda {a}güçlendi", "dolar son 3 ayda {a}zayıfladı"),
                   "en": ("the dollar has strengthened{a} over the past three months", "the dollar has weakened{a} over the past three months")},
    "real10_3m":  {"tr": ("reel faizler {a}yükseldi", "reel faizler {a}geriledi"),
                   "en": ("real yields have risen{a}", "real yields have fallen{a}")},
    "netliq_13w": {"tr": ("Fed net likiditesi {a}azaldı", "Fed net likiditesi {a}arttı"),
                   "en": ("Fed net liquidity has shrunk{a}", "Fed net liquidity has grown{a}")},
}


def join(items, lang):
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + (" ve " if lang == "tr" else " and ") + items[-1]


def cap(s):
    return s[:1].upper() + s[1:] if s else s


def liquidity(score, effects, lang):
    heads, tails = [], []
    for k, e in effects.items():
        if e is None or abs(e) < 0.35 or k not in CLAUSES:
            continue
        a = ("sert " if lang == "tr" else " sharply") if abs(e) >= 1 else ""
        txt = CLAUSES[k][lang][0 if e < 0 else 1].format(a=a)
        (heads if e < 0 else tails).append(txt)
    if lang == "tr":
        head = f"Likidite rüzgârı: {regime(score, lang)} ({num(score, 2, lang)})."
        bu = lambda xs: "bunlar" if len(xs) > 1 else "bu"
        if heads and tails:
            body = f"{cap(join(heads, lang))}; {bu(heads)} skoru aşağı çekiyor. {cap(join(tails, lang))}; {bu(tails)} ise yukarı itiyor."
        elif heads:
            body = f"{cap(join(heads, lang))}; {bu(heads)} skoru aşağı çekiyor."
        elif tails:
            body = f"{cap(join(tails, lang))}; {bu(tails)} skoru yukarı itiyor."
        else:
            body = "Üç bileşen de nötre yakın."
    else:
        head = f"The liquidity wind is {regime(score, lang)} ({num(score, 2, lang)})."
        if heads and tails:
            body = f"{cap(join(heads, lang))}, pulling the score down; {join(tails, lang)}, pushing it up."
        elif heads:
            body = f"{cap(join(heads, lang))}, pulling the score down."
        elif tails:
            body = f"{cap(join(tails, lang))}, pushing the score up."
        else:
            body = "All three components are close to neutral."
    return f"{head} {body}"


def history(stats, score, lang):
    name = "Ters rüzgâr" if score < -0.5 else "Destekleyici" if score > 0.5 else "Nötr"
    st = next((s for s in stats if s["name"] == name), None)
    if not st or st.get("r90") is None:
        return ""
    if lang == "tr":
        return (f"Geçmişte skor bu bölgedeyken BTC'nin sonraki 90 günlük getirisi ortalama {pct(st['r90'], lang, 1, True)} oldu; "
                f"yükselişle kapanma oranı %{st['hit90']}.")
    return (f"Historically, when the score was in this zone, BTC returned {pct(st['r90'], lang, 1, True)} on average "
            f"over the next 90 days and finished higher {st['hit90']}% of the time.")


POS_NAMES = {"basis_ann": ("CME primi", "the CME basis"), "funding": ("funding oranları", "funding rates"),
             "etf_5d": ("ETF akışları", "ETF flows"), "mvrv": ("MVRV", "MVRV")}


def positioning(pos, lang):
    tr = lang == "tr"
    lows = [POS_NAMES[k][0 if tr else 1] for k, v in pos.items() if k in POS_NAMES and v <= 10]
    highs = [POS_NAMES[k][0 if tr else 1] for k, v in pos.items() if k in POS_NAMES and v >= 90]
    cot = pos.get("cot_lev_oi")
    parts = []
    if lows:
        parts.append(f"{cap(join(lows, lang))} son iki yılın en düşük dilimlerinde" if tr
                     else f"{cap(join(lows, lang))} {'is' if len(lows) == 1 else 'are'} in the lowest tenth of the past two years")
    if highs:
        parts.append(f"{join(highs, lang)} {'en yüksek' if lows else 'son iki yılın en yüksek'} dilimlerinde" if tr
                     else f"{join(highs, lang)} {'is' if len(highs) == 1 else 'are'} in the highest tenth")
    if cot is not None and (cot >= 90 or cot <= 10):
        parts.append(("hedge fonlar CME'de son iki yılın en az short olduğu seviyede" if cot >= 90 else
                      "hedge fonlar CME'de son iki yılın en çok short olduğu seviyede") if tr else
                     ("hedge funds are the least short on CME in two years" if cot >= 90 else
                      "hedge funds are the most short on CME in two years"))
    if tr:
        lead = ("Konumlanma sığ: kalabalık yok." if len(lows) > len(highs) else
                "Konumlanma kalabalık." if len(highs) > len(lows) else
                "Konumlanma olağan aralıkta." if not parts else "Konumlanma karışık.")
        return lead + (" " + cap("; ".join(parts)) + "." if parts else " Belirgin bir uç değer yok.")
    lead = ("Positioning is light: the market is not crowded." if len(lows) > len(highs) else
            "Positioning is crowded." if len(highs) > len(lows) else
            "Positioning is within its normal range." if not parts else "Positioning is mixed.")
    return lead + (" " + cap("; ".join(parts)) + "." if parts else " No notable extremes.")


def probability(f, b, h, lang):
    if not f:
        return ""
    tr = lang == "tr"
    weak = not b or (b.get("skill_brier_base", 0) < 0.02 and b.get("skill_rps_base", 0) < 0.02)
    if weak:
        return (f"{h} günlük ufukta modelin geçmişte koşulsuz tahmine karşı bir avantajı olmadı; bu ufuktaki dağılımı yalnızca bağlam olarak okuyun."
                if tr else f"Over {h} days the model has had no edge over the base rate in past tests; read this distribution as context only.")
    d = f["p_up"] - f["base_up"]
    tilt = ("normalden biraz daha temkinli" if d <= -0.03 else "normalden biraz daha olumlu" if d >= 0.03 else "normalden farklı değil") if tr \
        else ("slightly more cautious than usual" if d <= -0.03 else "slightly more positive than usual" if d >= 0.03 else "no different from usual")
    s = (f"Önümüzdeki {h} gün için yükseliş olasılığı {pct(100 * f['p_up'], lang)}; normalde {pct(100 * f['base_up'], lang)}. Tablo {tilt}."
         if tr else f"For the next {h} days the probability of a rise is {pct(100 * f['p_up'], lang)}, against {pct(100 * f['base_up'], lang)} normally. The picture is {tilt}.")
    dd = f["p_down20"] - f["base_down20"]; du = f["p_up20"] - f["base_up20"]
    if dd >= 0.04:
        s += (f" Sert düşüş (%20'den fazla) olasılığı {pct(100 * f['p_down20'], lang)} ile normalin ({pct(100 * f['base_down20'], lang)}) üstünde."
              if tr else f" The chance of a sharp fall (over 20%) is {pct(100 * f['p_down20'], lang)}, above the usual {pct(100 * f['base_down20'], lang)}.")
    elif du >= 0.04:
        s += (f" Sert yükseliş (%20'den fazla) olasılığı {pct(100 * f['p_up20'], lang)} ile normalin ({pct(100 * f['base_up20'], lang)}) üstünde."
              if tr else f" The chance of a sharp rise (over 20%) is {pct(100 * f['p_up20'], lang)}, above the usual {pct(100 * f['base_up20'], lang)}.")
    else:
        s += " Sert hareket olasılıkları normale yakın." if tr else " The odds of a sharp move are close to normal."
    return s


def ledger(summary, lang):
    tr = lang == "tr"
    s90 = (summary or {}).get("90")
    if s90 and s90.get("n"):
        better = s90["rps"] < s90["rps_base"]
        return (f"Sonuçlanan {s90['n']} adet 90 günlük tahminde model koşulsuz tahminden {'daha isabetli' if better else 'daha isabetsiz'}."
                if tr else f"Across {s90['n']} resolved 90-day forecasts, the model has been {'more' if better else 'less'} accurate than the base rate.")
    first, nxt = (summary or {}).get("first"), (summary or {}).get("next_due")
    if first and nxt:
        return (f"Tahmin defteri {date_txt(first, lang)} tarihinde başladı; ilk sonuç {date_txt(nxt, lang)} tarihinde gelecek."
                if tr else f"The forecast ledger started on {date_txt(first, lang)}; the first result is due on {date_txt(nxt, lang)}.")
    return ""


def build(data):
    S = data["series"]
    def last(k):
        a = S.get(k) or []
        for v in reversed(a):
            if v is not None:
                return v
        return None
    score = last("score_liq")
    if score is None:
        return {}
    effects = {}
    for k, sign in data.get("parts", {}).get("score_liq", []):
        z = [v for v in (data.get("z", {}).get(k) or []) if v is not None]
        effects[k] = z[-1] * sign if z else None
    fc, bt = data.get("forecast", {}), data.get("backtest", {})
    out = {}
    for lang in ("tr", "en"):
        o = {"liquidity": liquidity(score, effects, lang),
             "history": history(data.get("liq_stats", []), score, lang),
             "positioning": positioning(data.get("pos_pct", {}), lang),
             "prob90": probability(fc.get("90"), bt.get("90"), 90, lang),
             "prob30": probability(fc.get("30"), bt.get("30"), 30, lang),
             "ledger": ledger(data.get("ledger_summary"), lang)}
        o["today"] = " ".join(x for x in (o["liquidity"], o["prob90"].split(". ")[0] + "." if o["prob90"] else "") if x)
        out[lang] = o
    return out
