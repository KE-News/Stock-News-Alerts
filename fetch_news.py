#!/usr/bin/env python3
# Simple fetcher for GitHub Actions.
# IMPORTANT: Add your Alpha Vantage API key to GitHub secrets as ALPHA_VANTAGE_KEY.

import os, json, re
from datetime import datetime, timedelta, timezone
from urllib.request import urlopen
from urllib.parse import urlencode

ALPHA_VANTAGE_KEY = os.environ.get('ALPHA_VANTAGE_KEY')
FINNHUB_KEY = os.environ.get('FINNHUB_KEY')  # optional
TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN')  # optional
TELEGRAM_CHAT_ID = os.environ.get('TELEGRAM_CHAT_ID')      # optional

ROOT = os.path.dirname(__file__) or '.'
REPO_ROOT = os.path.abspath(os.path.join(ROOT, '..'))
ALERTS_JSON = os.path.join(REPO_ROOT, 'alerts.json')
SEEN_JSON = os.path.join(REPO_ROOT, 'alerts_seen.json')
TICKERS_TXT = os.path.join(REPO_ROOT, 'tickers.txt')

KEYWORDS = [
    r"earning", r"results", r"quarter", r"Q[1-4]", r"guidance", r"outlook",
    r"contract", r"deal", r"agreement", r"order", r"award",
    r"partnership", r"letter of intent", r"LOI", r"MOU", r"supplier"
]
KEYWORDS_RE = re.compile(r"(" + r"|".join(KEYWORDS) + r")", re.IGNORECASE)

MAX_AGE_HOURS = int(os.environ.get('MAX_AGE_HOURS', '72'))
NOW = datetime.now(timezone.utc)
SINCE = NOW - timedelta(hours=MAX_AGE_HOURS)

def read_tickers():
    raw = open(TICKERS_TXT, 'r', encoding='utf-8').read()
    toks = re.split(r"[\s,]+", raw)
    return sorted({t.strip().upper() for t in toks if t.strip()})

def classify_category(text: str) -> str:
    t = text.lower()
    if re.search(r"earnings|results|quarter|guidance|outlook|q[1-4]", t):
        return 'Earnings/Guidance'
    if re.search(r"contract|deal|agreement|order|award|supplier|partnership|mou|letter of intent|loi", t):
        return 'Contracts/Deals'
    return 'Other'

def fetch_alpha_vantage(ticker):
    if not ALPHA_VANTAGE_KEY: return []
    params = {
        'function': 'NEWS_SENTIMENT',
        'tickers': ticker,
        'apikey': ALPHA_VANTAGE_KEY,
        'sort': 'LATEST',
        'limit': 50
    }
    url = 'https://www.alphavantage.co/query?' + urlencode(params)
    try:
        with urlopen(url, timeout=20) as r:
            data = json.load(r)
    except Exception:
        return []
    feed = []
    for a in data.get('feed', []):
        tp = a.get('time_published')
        if not tp: continue
        try:
            dt = datetime.strptime(tp, '%Y%m%dT%H%M%S').replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if dt < SINCE: continue
        headline = a.get('title') or ''
        summary = a.get('summary') or ''
        url = a.get('url')
        source = a.get('source')
        if not url: continue
        text = f"{headline}\n{summary}"
        if not KEYWORDS_RE.search(text):
            continue
        feed.append({
            'ticker': ticker,
            'headline': headline.strip(),
            'summary': summary.strip()[:400],
            'url': url,
            'source': source,
            'published_at': dt.isoformat(),
            'category': classify_category(text)
        })
    return feed

def fetch_finnhub(ticker):
    if not FINNHUB_KEY: return []
    frm = (NOW - timedelta(days=3)).date().isoformat()
    to  = NOW.date().isoformat()
    url = f"https://finnhub.io/api/v1/company-news?symbol={ticker}&from={frm}&to={to}&token={FINNHUB_KEY}"
    try:
        with urlopen(url, timeout=20) as r:
            data = json.load(r)
    except Exception:
        return []
    feed = []
    for a in data:
        ts = a.get('datetime')
        if ts is None: continue
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        if dt < SINCE: continue
        headline = a.get('headline') or ''
        summary = a.get('summary') or ''
        url = a.get('url')
        source = a.get('source')
        if not url: continue
        text = f"{headline}\n{summary}"
        if not KEYWORDS_RE.search(text):
            continue
        feed.append({
            'ticker': ticker,
            'headline': headline.strip(),
            'summary': summary.strip()[:400],
            'url': url,
            'source': source,
            'published_at': dt.isoformat(),
            'category': classify_category(text)
        })
    return feed

def telegram_send(msg: str):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID: return
    try:
        params = urlencode({ 'chat_id': TELEGRAM_CHAT_ID, 'text': msg, 'disable_web_page_preview': True })
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage?{params}"
        urlopen(url, timeout=10).read()
    except Exception:
        pass

def load_json(path, default):
    if not os.path.exists(path): return default
    try:
        return json.load(open(path, 'r', encoding='utf-8'))
    except Exception:
        return default

def save_json(path, obj):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)

def main():
    tickers = read_tickers()
    all_items = []
    for t in tickers:
        all_items.extend(fetch_alpha_vantage(t))
        all_items.extend(fetch_finnhub(t))

    seen_keys = set()
    deduped = []
    for a in sorted(all_items, key=lambda x: x['published_at']):
        k = (a['ticker'], a['url'])
        if k in seen_keys: continue
        seen_keys.add(k)
        deduped.append(a)

    out = {
        'generated_at': NOW.isoformat(),
        'tickers': tickers,
        'alerts': sorted(deduped, key=lambda x: x['published_at'], reverse=True)
    }
    save_json(ALERTS_JSON, out)

    seen = load_json(SEEN_JSON, { 'keys': [] })
    seen_set = set(seen.get('keys', []))

    new_items = []
    for a in out['alerts']:
        key = a['ticker'] + '|' + a['url']
        if key not in seen_set:
            new_items.append(a)
            seen_set.add(key)

    if new_items:
        new_items = sorted(new_items, key=lambda x: x['published_at'])[:20]
        for a in new_items:
            msg = f"[{a['ticker']}] {a['category']}: {a['headline']}\n{a['url']}"
            telegram_send(msg)

    save_json(SEEN_JSON, { 'keys': sorted(list(seen_set)) })

if __name__ == '__main__':
    main()
