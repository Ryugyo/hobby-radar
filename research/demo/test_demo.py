"""仓库根目录运行 python -B -m unittest discover -s research/demo -v。"""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from threading import Thread
import unittest

from research.demo.__main__ import Handler
from research.demo.flow import catalog, simulate


def play(*actions, code="XZ-01S", new=9000, used=8000):
    return simulate(code, new, used, list(actions))


def edit(text):
    return {"text": text}


def alerts(result):
    return [(item["seq"], item["post"], item["price"]) for item in result["inbox"]]


class Playback(unittest.TestCase):
    def test_catalog(self):
        self.assertEqual(len(catalog("星舟")), 2)
        for term in ("套装", "星舟推进套装", "星舟套装", "xz-01s"):
            self.assertEqual([m.code for m in catalog(term)], ["XZ-01S"])
        self.assertEqual([m.code for m in catalog("机体")], ["XZ-01"])
        self.assertFalse(catalog("不存在的型号"))

    def test_simulated_source_and_independent_recheck(self):
        first = play()
        self.assertEqual(len(first["rows"]), 7)
        self.assertEqual(first["history"][0]["units"], 5)
        self.assertEqual(first["history"][0]["posts"], 4)
        self.assertFalse(first["inbox"])
        changed = play("next", "repeat")
        self.assertEqual(alerts(changed), [(2, "A01", 8800)])
        self.assertEqual(changed["inbox"][0]["paths"], ["旧帖复查"])
        self.assertEqual(changed["inbox"][0]["previous"], 9300)
        self.assertNotIn("alert", changed["rows"][0])
        self.assertEqual(alerts(play("next", code="XZ-01", new=7000, used=6200)), [(2, "A01", 6800)])

    def test_failed_empty_recovery(self):
        for n, state, last in [(2, "failed", 2), (3, "complete", 4)]:
            data = play(*(["next"] * n))
            self.assertEqual(data["lastSuccess"], last)
            self.assertEqual(data["history"][-1]["state"], state)
            self.assertEqual(data["rows"], [])
            self.assertIn(("A01", 8800, 2), [(r["post"], r["price"], r["seq"]) for r in data["latest"]])
        self.assertEqual(alerts(play(*(["next"] * 4))), [(2, "A01", 8800)])
        self.assertEqual(play()["lastSuccess"], 1)

    def test_reorder_missing_and_reentry(self):
        data = play(
            edit("推进器 500元；星舟机体 全新 6000；星舟套装 全新 9,000元"),
            edit("星舟推进套装 全新 8100元；推进器 300元"),
            edit("星舟机体 全新 6000"),
            edit("星舟套装 全新 面议"),
            edit("星舟套装 全新 8700元"),
            edit("星舟套装 全新 9001元"),
            edit("星舟套装 全新 8900元"))
        self.assertEqual(alerts(data), [(2, "A01", 9000), (8, "A01", 8900)])
        self.assertEqual(data["inbox"][0]["line"], "星舟套装 全新 9,000元")

    def test_duplicate_target_does_not_depend_on_order(self):
        hit = edit("星舟套装 全新 8888元")
        for parts in [("9001", "8800"), ("8800", "9001"), ("8800", "8800")]:
            conflict = edit("星舟套装 全新 " + parts[0] + "\nXZ-01S 全新 " + parts[1])
            data = play(hit, conflict)
            rows = [r for r in data["rows"] if r["post"] == "A01"]
            self.assertEqual([(r["price"], r["status"]) for r in rows], [(None, "review")] * 2)
            self.assertEqual(alerts(play(hit, conflict, hit)), [(2, "A01", 8888)])

    def test_condition_and_intent(self):
        data = play(*(edit(line) for line in (
            "星舟套装 8500元", "星舟套装 拆摆 8500元", "星舟套装 全新 8500元",
            "星舟套装 已售", "星舟套装 拆摆 8000元")))
        self.assertEqual(alerts(data), [(4, "A01", 8500), (6, "A01", 8000)])
        for line in ("星舟机体 全新 6000", "求购星舟套装 3500", "星舟套装 空盒 400",
                     "推进器 全新 2200", "星舟套装 全新 9300 配件 200", "星舟套装 现货 100"):
            self.assertFalse(alerts(play(edit(line))), line)

    def test_unclear_scope_or_amount_never_alerts(self):
        for line in ("星舟套装 全新 8000元。已售", "星舟套装 全新 8000元；已售",
                     "星舟套装 全新 80 90元", "星舟套装 全新 现货 转单只收800尾款7900元",
                     "求购星舟机体 全新 6800元，星舟套装 全新 8500元",
                     "整帖仅展示\n星舟套装 全新 8500元", "星舟套装 全新 88,000,000,000元"):
            with self.subTest(text=line):
                self.assertFalse(alerts(play(edit(line))))

    def test_transfer_and_equal_prices_across_posts(self):
        data = play(edit("星舟套装 全新 转单只收800，尾款8300"),
                    edit("星舟套装 全新 转单只收800，尾款8200"))
        self.assertEqual(alerts(data), [(3, "A01", 9000)])
        self.assertEqual(data["inbox"][0]["kind"], "transfer")
        data = play(edit("星舟套装 二手 8500"), used=8500)
        self.assertEqual(alerts(data), [(1, "B02", 8500), (2, "A01", 8500)])

    def test_reject_bad_replay(self):
        for case in ([edit(" ")], [edit("；；")], [edit("x" * 501)], ["skip"], ["start"],
                     ["next", "next", edit("x")], ["repeat"] * 41):
            with self.assertRaises(ValueError, msg=case):
                play(*case)
        for invalid in (0, True, -3, 1.1, None):
            with self.assertRaises(ValueError):
                play(new=invalid)


class BrowserAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=cls.server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def call(self, path, data=None, origin=None):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        try:
            conn.request("GET" if data is None else "POST", path, data, headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_local_assets_and_replay(self):
        for url in ("/", "/style.css", "/model.svg", "/demo.js"):
            self.assertEqual(self.call(url)[0], 200)
        code = json.loads(self.call("/api/catalog?q=XZ-01S")[1])[0]["code"]
        for actions, expected in [(["next", "repeat"], [(2, "A01", 8800)]), ([], [])]:
            request = dict(code=code, new=9000, used=8000, actions=actions)
            status, response = self.call("/api/replay", json.dumps(request))
            self.assertEqual(status, 200)
            self.assertEqual(alerts(json.loads(response)), expected)

    def test_unavailable_resources(self):
        self.assertEqual(self.call("/flow.py")[0], 404)
        self.assertEqual(self.call("/api/replay", "bad")[0], 400)
        self.assertEqual(self.call("/api/replay", "{}", "https://other.invalid")[0], 403)
