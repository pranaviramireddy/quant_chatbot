import os, re, time, csv, io
from typing import List, Tuple

from flask import Flask, request, jsonify
import requests
import numpy as np
import faiss
from sentence_transformers import SentenceTransformer
import yfinance as yf  # <- new

# ----------------------------
# Config
# ----------------------------
FINNHUB_API_KEY = "YOUR_REAL_FINNHUB_KEY"  # set your real key
KNOWLEDGE_FILE = "stock_knowledge.txt"
EMBED_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
TOP_K = 3
CACHE_TTL = 60  # seconds

# ----------------------------
# App + CORS
# ----------------------------
app = Flask(__name__)
@app.after_request
def add_cors_headers(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    resp.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    return resp

# ----------------------------
# KB load + embeddings + index
# ----------------------------
def load_chunks(path: str):
    with open(path, "r", encoding="utf-8") as f:
        text = f.read().strip()
    return [c.strip() for c in re.split(r"\n\s*\n", text) if c.strip()]

model = SentenceTransformer(EMBED_MODEL_NAME)
chunks: List[str] = load_chunks(KNOWLEDGE_FILE)

def embed_texts(texts: List[str]) -> np.ndarray:
    embs = model.encode(texts, normalize_embeddings=True)
    return np.asarray(embs, dtype="float32")

embeddings = embed_texts(chunks)
index = faiss.IndexFlatIP(embeddings.shape[1]); index.add(embeddings)

def rag_answer(query: str) -> dict:
    q_emb = embed_texts([query]); scores, idxs = index.search(q_emb, TOP_K)
    top = idxs[0][0]
    if top == -1:
        return {"ok": True, "answer": "No relevant information found in knowledge base.", "sources": []}
    return {"ok": True, "answer": chunks[top], "sources": [{"type": "kb", "chunk_index": int(top)}]}

# ----------------------------
# Price intent
# ----------------------------
PRICE_RE = re.compile(r"(?:^|[\s,;])(?:price|quote|live|current)\s*(?:of|for)?\s*([A-Za-z0-9.\-:]{1,20})", re.IGNORECASE)
def is_price_query(q: str) -> Tuple[bool, str]:
    m = PRICE_RE.search(q.strip())
    if m: return True, m.group(1).strip().upper()
    if re.fullmatch(r"[A-Za-z0-9.\-:]{1,20}", q.strip()): return True, q.strip().upper()
    return False, ""

# ----------------------------
# Tiny cache
# ----------------------------
CACHE = {}
def cache_get(key):
    rec = CACHE.get(key); 
    return None if not rec else (rec[1] if time.time() - rec[0] < CACHE_TTL else None)
def cache_set(key, val): CACHE[key] = (time.time(), val)

# ----------------------------
# Providers
# ----------------------------
def _fh_quote(symbol: str) -> dict:
    r = requests.get("https://finnhub.io/api/v1/quote",
                     params={"symbol": symbol, "token": FINNHUB_API_KEY},
                     timeout=(3.0, 4.0))
    r.raise_for_status(); return r.json()

def _stooq_symbol(sym: str) -> str:
    base, suff = (sym.split(".")[0], sym.split(".")[-1].lower() if "." in sym else "")
    if suff in ("", "us", "nyse", "nasdaq"): return f"{base}.us"
    if suff in ("l", "lse", "uk"): return f"{base}.uk"
    return sym.lower()  # try as-is

def _stooq_quote(symbol: str) -> dict:
    s = _stooq_symbol(symbol)
    url = "https://stooq.com/q/l/"; params = {"s": s, "f": "sd2t2ohlcv", "h": "", "e": "csv"}
    r = requests.get(url, params=params, headers={"User-Agent":"Mozilla/5.0"}, timeout=(3.0,4.0))
    r.raise_for_status()
    row = next(csv.DictReader(io.StringIO(r.text)))
    close = row.get("Close")
    if not close or close == "N/D": raise ValueError("Stooq no data")
    def f(x): 
        try: return float(x) if x not in ("N/D","",None) else None
        except: return None
    return {"ok": True, "symbol": (row.get("Symbol") or s).upper(), "price": f(close),
            "open": f(row.get("Open")), "high": f(row.get("High")), "low": f(row.get("Low")),
            "prev_close": None, "note": "All values shown in a generic unit of currency. Source: Stooq (may be delayed)."}

def _yf_quote(symbol: str) -> dict:
    # yfinance handles Yahoo cookies and headers internally
    t = yf.Ticker(symbol)
    fi = getattr(t, "fast_info", None)
    price = None
    opens = highs = lows = prev = None
    if fi:
        price = getattr(fi, "last_price", None) or getattr(fi, "last_price", None)
        opens = getattr(fi, "open", None)
        highs = getattr(fi, "day_high", None)
        lows = getattr(fi, "day_low", None)
        prev = getattr(fi, "previous_close", None)
    if not price:
        info = t.info or {}
        price = info.get("regularMarketPrice") or info.get("currentPrice")
        opens = info.get("regularMarketOpen"); highs = info.get("regularMarketDayHigh")
        lows = info.get("regularMarketDayLow"); prev = info.get("regularMarketPreviousClose")
    if not price:
        raise ValueError("yfinance no price")
    return {"ok": True, "symbol": symbol, "price": float(price),
            "open": (float(opens) if opens is not None else None),
            "high": (float(highs) if highs is not None else None),
            "low":  (float(lows)  if lows  is not None else None),
            "prev_close": (float(prev) if prev is not None else None),
            "note": "All values shown in a generic unit of currency. Source: Yahoo (may be delayed)."}

def _alts_for(symbol: str):
    base, *rest = symbol.split("."); suf = rest[0].upper() if rest else ""
    if suf == "NS": alts = [f"{base}.NS", f"{base}.BO", base]
    elif suf == "BO": alts = [f"{base}.BO", f"{base}.NS", base]
    elif suf == "L":  alts = [f"{base}.L", base, f"{base}.UK"]
    else:             alts = [symbol, f"{base}.NS", f"{base}.BO", f"{base}.L", f"{base}.UK", f"{base}.US"]
    # dedupe
    seen, out = set(), []
    for s in alts:
        if s not in seen: seen.add(s); out.append(s)
    return out

# ----------------------------
# Price router
# ----------------------------
def get_stock_price(symbol: str) -> dict:
    k = ("px", symbol.upper())
    cached = cache_get(k)
    if cached: return cached

    # 1) Finnhub first (US best)
    try:
        print(f"[price] finnhub -> {symbol}")
        d = _fh_quote(symbol); c = d.get("c")
        if c and float(c) != 0.0:
            out = {"ok": True, "symbol": symbol, "price": d["c"],
                   "open": d.get("o"), "high": d.get("h"), "low": d.get("l"),
                   "prev_close": d.get("pc"),
                   "note": "All values shown in a generic unit of currency."}
            cache_set(k, out); return out
    except Exception as e:
        print(f"[price] finnhub err: {e}")

    # 2) Stooq for US/UK formats
    try:
        print(f"[price] stooq  -> {symbol}")
        out = _stooq_quote(symbol); cache_set(k, out); return out
    except Exception as e:
        print(f"[price] stooq err: {e}")

    # 3) yfinance for India/others and as last resort
    for sym_try in _alts_for(symbol):
        try:
            print(f"[price] yfin   -> {sym_try}")
            out = _yf_quote(sym_try); cache_set(k, out); return out
        except Exception as e:
            print(f"[price] yfin err {sym_try}: {e}")

    return {"ok": False, "message": f"Live price unavailable right now for {symbol}. Try another symbol."}

# ----------------------------
# Routes
# ----------------------------
@app.route("/chat", methods=["POST", "OPTIONS"])
def chat():
    if request.method == "OPTIONS": return ("", 204)
    data = request.get_json(force=True, silent=True) or {}
    user_msg = (data.get("message") or "").strip()
    if not user_msg: return jsonify({"ok": False, "message": "Empty message."}), 400

    is_price, symbol = is_price_query(user_msg)
    if is_price:
        out = get_stock_price(symbol)
        return jsonify(out), (200 if out.get("ok") else 502)
    return jsonify(rag_answer(user_msg)), 200

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
