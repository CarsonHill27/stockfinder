def network_ok() -> bool:
    """Live if *any* core source answers (Reddit alone can be blocked now).

    All three are tried at the same time and the first good answer wins, so a
    normal launch waits ~0.3 s here instead of up to 18 s when one is slow."""
    import requests
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    urls = ("https://query1.finance.yahoo.com/v8/finance/chart/SPY?range=1d",
            "https://apewisdom.io/api/v1.0/filter/all-stocks/page/1",
            "https://www.reddit.com/r/stocks/hot.json?limit=1")

    def probe(url):
        try:
            r = requests.get(url, timeout=4, headers={"User-Agent": "Mozilla/5.0 stockfinder"})
            return 200 <= r.status_code < 300
        except Exception:
            return False
    pool = ThreadPoolExecutor(max_workers=3)
    pending = {pool.submit(probe, u) for u in urls}
    try:
        while pending:
            done, pending = wait(pending, timeout=5, return_when=FIRST_COMPLETED)
            if not done:
                return False
            if any(f.result() for f in done):
                return True
        return False
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
