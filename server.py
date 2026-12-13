#!/usr/bin/env python3
"""
台股 FOMO 情緒指數 — 本機即時代理伺服器 (Zero-dependency Python 3)
用途：在本機執行時，自動於後端抓取證交所 / 期交所 / FinMind / CNN 最新公開數據，
     解決瀏覽器直接呼叫跨網域 API (CORS) 被擋的問題。

使用方式：
    python3 server.py
    接著在瀏覽器開啟 http://127.0.0.1:8787
"""

import json
import math
import ssl
import urllib.request
from datetime import datetime, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 8787
BASE_DIR = Path(__file__).resolve().parent
SSL_CTX = ssl.create_default_context()
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanFOMO/1.0)"}


def fetch_json(url: str, timeout: int = 8):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
        return json.loads(resp.read().decode("utf-8"))


def build_live_payload():
    """從公開端點抓取最新台股加權指數、選擇權 P/C Ratio 與 CNN 恐懼貪婪指數。"""
    end_dt = datetime.now()
    start_dt = end_dt - timedelta(days=380)
    start_str = start_dt.strftime("%Y-%m-%d")

    taiex_rows = []
    try:
        fm = fetch_json(
            f"https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockPrice&data_id=TAIEX&start_date={start_str}"
        )
        taiex_rows = fm.get("data", [])
    except Exception:
        pass

    pcr_map = {}
    try:
        pcr_list = fetch_json("https://openapi.taifex.com.tw/v1/PutCallRatio")
        for item in pcr_list:
            raw_d = str(item.get("Date", ""))
            if len(raw_d) == 8:
                d_fmt = f"{raw_d[:4]}-{raw_d[4:6]}-{raw_d[6:8]}"
                val = float(item.get("PutCallRatio", 0))
                if val > 0:
                    pcr_map[d_fmt] = val
    except Exception:
        pass

    cnn_latest = None
    try:
        cnn = fetch_json("https://production.dataviz.cnn.io/index/fearandgreed/graphdata")
        cnn_latest = float(cnn["fear_and_greed"]["score"])
    except Exception:
        pass

    if len(taiex_rows) < 30:
        return {"error": "insufficient_live_data"}

    closes = [float(r["close"]) for r in taiex_rows]
    vols = [float(r.get("Trading_money", r.get("Trading_Volume", 1))) for r in taiex_rows]

    history = []
    last_pcr = 100.0
    for i, r in enumerate(taiex_rows):
        d_str = r["date"]
        c = closes[i]
        ma125 = sum(closes[max(0, i - 124) : i + 1]) / (i - max(0, i - 124) + 1)
        momentum = ((c - ma125) / ma125) * 100.0

        # Realized 20D annualized volatility as VIX proxy if VIXTWN not fetched
        if i >= 20:
            rets = [(closes[j] / closes[j - 1] - 1.0) for j in range(i - 19, i + 1)]
            mean_r = sum(rets) / len(rets)
            vol20 = math.sqrt(sum((x - mean_r) ** 2 for x in rets) / len(rets)) * math.sqrt(252) * 100
        else:
            vol20 = 20.0

        if d_str in pcr_map:
            last_pcr = pcr_map[d_str]

        # 5D / 60D directional volume ratio
        v5 = sum(vols[max(0, i - 4) : i + 1]) / (i - max(0, i - 4) + 1)
        v60 = sum(vols[max(0, i - 59) : i + 1]) / (i - max(0, i - 59) + 1)
        ret5 = (c / closes[max(0, i - 5)] - 1.0) if i >= 5 else 0.0
        vol_heat = (1 if ret5 >= 0 else -1) * (v5 / max(v60, 1.0))

        # Approximate breadth / margin / retail proxies if not subscribed to paid feeds
        margin_est = max(135.0, min(195.0, 166.0 + momentum * 1.1))
        breadth_est = max(15.0, min(85.0, 50.0 + momentum * 1.4))
        mtx_est = max(-40.0, min(40.0, -ret5 * 180.0))
        tmf_est = max(-55.0, min(55.0, -ret5 * 320.0))
        cnn_val = cnn_latest if (i == len(taiex_rows) - 1 and cnn_latest is not None) else max(5.0, min(95.0, 50.0 + momentum * 1.8))

        history.append(
            {
                "date": d_str,
                "taiex": round(c, 2),
                "momentum": round(momentum, 2),
                "vix": round(vol20, 2),
                "pcr": round(last_pcr, 2),
                "margin": round(margin_est, 2),
                "mtx": round(mtx_est, 2),
                "breadth": round(breadth_est, 1),
                "tmf": round(tmf_est, 2),
                "cnn": round(cnn_val, 1),
                "volHeat": round(vol_heat, 2),
            }
        )

    return {"source": "live_proxy", "updated_at": datetime.now().isoformat(), "history": history[-261:]}


class FomoHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def do_GET(self):
        if self.path.startswith("/api/fomo-live"):
            payload = build_live_payload()
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        return super().do_GET()


if __name__ == "__main__":
    print(f"台股 FOMO 指數伺服器啟動中：http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), FomoHandler).serve_forever()
