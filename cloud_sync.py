"""이 PC의 StockWatch 데이터를 Supabase 에 올려 github.io 화면에서 볼 수 있게 한다.

.env 에 SUPABASE_EMAIL / SUPABASE_PASSWORD 를 넣으면 켜진다. 토스 키는 올리지 않는다.
여러 PC 중 한 대만 올린다(stockwatch_claim).
"""
import json
import os
import socket
import threading
import time

import requests

# 아래 두 값은 공개해도 되는 값이다. 데이터는 DB 규칙(RLS)이 지킨다.
URL = "https://upnvgvmgcvucclwiqgam.supabase.co"
KEY = "sb_publishable_lvLDHFQ4gWwizXwQl_7D1Q_HLgE1qJq"

standby = False  # 다른 PC가 올리는 중이면 True (이 PC는 토스 점검을 쉰다)


class Cloud:
    def __init__(self, email, password):
        self.url = os.getenv("SUPABASE_URL", URL).rstrip("/")
        self.email, self.password = email, password
        self.s = requests.Session()
        self.uid, self.expires = None, 0

    def login(self):
        r = self.s.post(f"{self.url}/auth/v1/token?grant_type=password", headers={"apikey": KEY},
                        json={"email": self.email, "password": self.password}, timeout=15)
        if not r.ok:
            raise RuntimeError(f"Supabase 로그인 실패 ({r.status_code}). .env 의 이메일/비밀번호를 확인하세요")
        j = r.json()
        self.uid = j["user"]["id"]
        self.expires = time.time() + j.get("expires_in", 3600) - 120
        self.s.headers.update(apikey=KEY, Authorization=f"Bearer {j['access_token']}")

    def call(self, method, path, **kw):
        if time.time() > self.expires:
            self.login()
        r = self.s.request(method, f"{self.url}/rest/v1/{path}", timeout=15, **kw)
        if r.status_code == 401:
            self.expires = 0
        if not r.ok:
            raise RuntimeError(f"Supabase {r.status_code}: {r.text[:200]}")
        return r.json() if r.content else None

    def claim(self, host):
        return bool(self.call("POST", "rpc/stockwatch_claim", json={"p_host": host}))

    def put(self, key, data):
        if not self.uid:
            self.login()
        self.call("POST", "stockwatch_state?on_conflict=user_id,key",
                  headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
                  json={"user_id": self.uid, "key": key, "data": data})

    def get(self, key):
        rows = self.call("GET", f"stockwatch_state?select=data&key=eq.{key}")
        return rows[0]["data"] if rows else None


class Sync:
    def __init__(self, cloud, port):
        self.c, self.local = cloud, f"http://127.0.0.1:{port}"
        self.c2 = Cloud(cloud.email, cloud.password)  # 느린 작업 스레드용 연결
        self.host = socket.gethostname()
        self.sent = {}       # key -> 마지막으로 올린 내용 (안 바뀌면 다시 안 올림)
        self.due = {}        # 이름 -> 다음 실행 시각
        self.picks, self.holdings, self.names = {}, [], {}
        self.queue = []      # 그래프를 올릴 종목 차례
        self.cmd_ts = None

    def api(self, path, **kw):
        r = requests.get(f"{self.local}/api/{path}", timeout=60, **kw)
        r.raise_for_status()
        return r.json()

    def put(self, key, data, compare=None, cloud=None):
        sig = json.dumps(data if compare is None else compare, sort_keys=True, ensure_ascii=False, default=str)
        if self.sent.get(key) != sig:
            (cloud or self.c).put(key, data)
            self.sent[key] = sig

    def every(self, name, sec):
        if time.time() < self.due.get(name, 0):
            return False
        self.due[name] = time.time() + sec
        return True

    def symbols(self):
        top = [r["symbol"] for d in self.picks.values()
               for r in sorted(d.get("rows", []), key=lambda r: -(r.get("score") or 0))[:8]]
        return list(dict.fromkeys(self.holdings + top))

    def commands(self):
        """웹 화면에서 바꾼 설정을 이 PC에 적용"""
        cmd = self.c.get("cmd_settings")
        if not cmd or cmd.get("ts") == self.cmd_ts:
            return
        self.cmd_ts = cmd.get("ts")
        body = {k: cmd[k] for k in ("hold_days", "stop_pct", "take_pct") if k in cmd}
        requests.post(f"{self.local}/api/settings", json=body, timeout=20).raise_for_status()
        self.due.pop("live", None)

    def live(self):
        ov = self.api("account/overview")
        pf = self.api("portfolio")
        self.holdings = [h["symbol"] for h in ov.get("holdings", [])]
        syms = self.symbols()
        prices = self.api("live", params={"symbols": ",".join(syms)}).get("prices", {}) if syms else {}
        self.put("live", {"overview": ov, "portfolio": pf, "prices": prices})

    def charts(self, count=3):
        if not self.queue:
            self.queue = self.symbols()
        for sym in self.queue[:count]:
            self.one("chart:%s:5" % sym, "history", {"symbol": sym, "range": "", "tf": "5"}, trim=200)
            self.one("quote:%s" % sym, "quote", {"symbol": sym})
            if self.every("day:" + sym, 600):
                self.one("chart:%s:D" % sym, "history", {"symbol": sym, "range": "6M", "tf": "D"}, trim=200)
            if self.every("score:" + sym, 3600):
                self.one("score:%s" % sym, "score", {"symbol": sym})
        self.queue = self.queue[count:]

    def one(self, key, path, params, trim=None):
        try:
            data = self.api(path, params=params)
        except requests.RequestException:
            return  # 한 종목이 실패해도 나머지는 계속
        if trim and isinstance(data.get("points"), list):
            data["points"] = data["points"][-trim:]
        self.put(key, data, cloud=self.c2)

    def fast(self):
        """시세·알림·설정: 몇 초 안에 반영돼야 하는 것"""
        global standby
        standby = not self.c.claim(self.host)
        if standby:
            self.sent.clear()
            return
        self.commands()
        if self.every("live", 3):
            self.live()
        if self.every("alerts", 10):
            a = self.api("alerts")
            self.put("alerts", a, compare=a.get("alerts"))

    def slow(self):
        """후보·그래프·점수: 오래 걸려서 따로 돈다"""
        if standby:
            return
        if self.every("picks", 60):
            self.picks = {m: self.api("daytrade", params={"market": m}) for m in ("kr", "us")}
            self.put("picks", self.picks, cloud=self.c2)
        self.charts()

    def loop(self, step):
        last = ""
        while True:
            wait = 2
            try:
                step()
                last = ""
            except Exception as e:
                msg = f"{type(e).__name__}: {e}"
                if msg != last:  # 같은 오류는 한 번만 기록
                    print("[cloud 오류]", msg, flush=True)
                    last = msg
                wait = 15
            time.sleep(wait)

    def run(self):
        threading.Thread(target=self.loop, args=(self.slow,), daemon=True).start()
        self.loop(self.fast)

def start(port):
    email, password = os.getenv("SUPABASE_EMAIL"), os.getenv("SUPABASE_PASSWORD")
    if not (email and password):
        return False
    threading.Thread(target=Sync(Cloud(email, password), port).run, daemon=True).start()
    print("[cloud] Supabase 로 올리기 시작", flush=True)
    return True
