"""节点测速工具 - API 服务 (零依赖, 纯 Python 标准库)

启动: python app.py  (访问 http://127.0.0.1:8765 )
不需要 pip install 任何第三方包。
"""
import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import engine

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
os.makedirs(DATA, exist_ok=True)

_tasks = {}
_lock = threading.Lock()

# 资源/数据目录: 优先用环境变量注入(打包态), 否则用本文件所在目录
RES = os.environ.get("NODE_TOOL_RES") or os.path.dirname(os.path.abspath(__file__))
BASE = RES
DATA = os.environ.get("NODE_TOOL_DATA") or os.path.join(RES, "data")
os.makedirs(DATA, exist_ok=True)


def _task_loop(task_id, nodes, opts):
    t = _tasks[task_id]
    state_file = os.path.join(DATA, "%s.json" % task_id)

    def cb(stage, done, total, extra):
        t["stage"] = stage
        t["stage_done"] = done
        t["stage_total"] = total
        t["updated"] = time.time()
        t["stats"] = dict(t["stats"], **extra)

    try:
        res = engine.run_pipeline(nodes, opts, progress_cb=cb, state_file=state_file)
        t["status"] = "done"
        t["result"] = res
        t["done"] = True
    except Exception as e:
        t["status"] = "error"
        t["error"] = "%s: %s" % (type(e).__name__, e)
        t["done"] = True


COUNTRY_ZH = {
    "US": "美国", "HK": "香港", "TW": "台湾", "SG": "新加坡", "JP": "日本",
    "KR": "韩国", "GB": "英国", "DE": "德国", "FR": "法国", "NL": "荷兰",
    "CA": "加拿大", "AU": "澳大利亚", "IN": "印度", "VN": "越南", "TH": "泰国",
    "MY": "马来西亚", "ID": "印度尼西亚", "PH": "菲律宾", "RU": "俄罗斯",
    "TR": "土耳其", "BR": "巴西", "MX": "墨西哥", "ES": "西班牙", "IT": "意大利",
    "SE": "瑞典", "CH": "瑞士", "PL": "波兰", "UA": "乌克兰", "AE": "阿联酋",
    "CN": "中国", "MO": "澳门", "NZ": "新西兰", "IE": "爱尔兰", "FI": "芬兰",
    "NO": "挪威", "DK": "丹麦", "AT": "奥地利", "BE": "比利时", "CZ": "捷克",
    "RO": "罗马尼亚", "BG": "保加利亚", "HU": "匈牙利", "PT": "葡萄牙",
    "GR": "希腊", "IL": "以色列", "ZA": "南非", "AR": "阿根廷", "CL": "智利",
    "CO": "哥伦比亚", "PE": "秘鲁", "EG": "埃及", "NG": "尼日利亚", "KE": "肯尼亚",
    "PK": "巴基斯坦", "BD": "孟加拉国", "LK": "斯里兰卡", "NP": "尼泊尔",
    "KH": "柬埔寨", "MM": "缅甸", "LA": "老挝", "MN": "蒙古", "KZ": "哈萨克斯坦",
    "United States": "美国", "Germany": "德国", "United Kingdom": "英国",
    "Hong Kong": "香港", "Taiwan": "台湾", "Singapore": "新加坡", "Japan": "日本",
    "South Korea": "韩国", "Netherlands": "荷兰", "France": "法国", "Canada": "加拿大",
    "Australia": "澳大利亚", "India": "印度", "Russia": "俄罗斯", "Turkey": "土耳其",
    "Brazil": "巴西", "Spain": "西班牙", "Italy": "意大利", "Sweden": "瑞典",
    "Switzerland": "瑞士", "Poland": "波兰", "Ukraine": "乌克兰", "China": "中国",
    "Vietnam": "越南", "Thailand": "泰国", "Malaysia": "马来西亚", "Indonesia": "印度尼西亚",
    "Philippines": "菲律宾", "Mexico": "墨西哥", "Argentina": "阿根廷",
}


def _place(w):
    cc = (w.get("country") or "").strip()
    city = (w.get("city") or "").strip()
    name = COUNTRY_ZH.get(cc.upper()) or COUNTRY_ZH.get(cc, cc)
    if not name or name == "?":
        return "未知位置"
    return name + ("·" + city if city else "")


def _build_config(winners, kind):
    tags = ["%02d|%s|%dKB/s|%dms" % (i + 1, _place(w),
            w.get("kbps", 0), w.get("lat_ms", 0))
            for i, w in enumerate(winners)]

    if kind == "singbox":
        outs = []
        for t, w in zip(tags, winners):
            ob = {"tag": t, "type": "http", "server": w["server"],
                  "server_port": w["port"]}
            if w["tls"]:
                ob["tls"] = {"enabled": True, "server_name": w["server"],
                             "insecure": True}
            outs.append(ob)
        cfg = {}
        cfg["log"] = {"level": "warn", "timestamp": True}
        cfg["inbounds"] = [{"type": "mixed", "tag": "mixed-in",
                            "listen": "127.0.0.1", "listen_port": 2080}]
        cfg["outbounds"] = outs + [
            {"type": "selector", "tag": "\U0001F680 \u8282\u70B9\u9009\u62E9",
             "outbounds": ["\u267B\uFE0F \u81EA\u52A8\u9009\u62E9"] + tags,
             "default": tags[0]},
            {"type": "urltest", "tag": "\u267B\uFE0F \u81EA\u52A8\u9009\u62E9",
             "outbounds": tags,
             "url": "http://www.gstatic.com/generate_204",
             "interval": "3m", "tolerance": 50},
            {"type": "direct", "tag": "direct"},
            {"type": "block", "tag": "block"},
            {"type": "dns", "tag": "dns-out"}]
        cfg["route"] = {
            "rules": [{"protocol": "dns", "outbound": "dns-out"},
                      {"geoip": ["cn", "private"], "outbound": "direct"}],
            "final": "\U0001F680 \u8282\u70B9\u9009\u62E9",
            "auto_detect_interface": True}
        cfg["dns"] = {
            "servers": [
                {"tag": "proxy", "address": "https://dns.google/dns-query",
                 "detour": "\U0001F680 \u8282\u70B9\u9009\u62E9"},
                {"tag": "local", "address": "223.5.5.5", "detour": "direct"}],
            "rules": [{"geosite": ["cn"], "server": "local"}],
            "final": "proxy", "strategy": "prefer_ipv4"}
        return json.dumps(cfg, ensure_ascii=False, indent=1)

    L = ["proxies:"]
    for t, w in zip(tags, winners):
        L.append('  - name: "%s"' % t)
        L.append("    type: http")
        L.append("    server: %s" % w["server"])
        L.append("    port: %d" % w["port"])
        if w["tls"]:
            L += ["    tls: true", "    skip-cert-verify: true",
                  "    sni: %s" % w["server"]]
    L += ["proxy-groups:", '  - name: "\U0001F680 \u8282\u70B9\u9009\u62E9"',
          "    type: select",
          '    proxies: ["\u267B\uFE0F \u81EA\u52A8\u9009\u62E9", '
          + ", ".join('"%s"' % x for x in tags) + "]",
          '  - name: "\u267B\uFE0F \u81EA\u52A8\u9009\u62E9"',
          "    type: url-test",
          "    url: http://www.gstatic.com/generate_204", "    interval: 180",
          "    proxies: [" + ", ".join('"%s"' % x for x in tags) + "]"]
    L += ["rules:", "  - GEOIP,CN,DIRECT",
          "  - MATCH,\U0001F680 \u8282\u70B9\u9009\u62E9"]
    return "\n".join(L) + "\n"


def _csv_text(winners):
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["排名", "服务器", "端口", "TLS", "速度KB/s", "延迟ms",
                "国家", "城市", "ISP", "原标签"])
    for i, r in enumerate(winners, 1):
        w.writerow([i, r["server"], r["port"], "是" if r["tls"] else "否",
                    r.get("kbps", 0), r.get("lat_ms", 0),
                    r.get("country", ""), r.get("city", ""),
                    r.get("isp", ""), r.get("tag", "")])
    return buf.getvalue()


def _load_subs():
    p = os.path.join(DATA, "subs.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []


def _save_subs(lst):
    json.dump(lst, open(os.path.join(DATA, "subs.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, path):
        with open(path, encoding="utf-8") as f:
            body = f.read().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body_json(self):
        ln = int(self.headers.get("Content-Length") or 0)
        if not ln:
            return {}
        return json.loads(self.rfile.read(ln).decode("utf-8"))

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/":
            return self._html(os.path.join(BASE, "templates", "index.html"))
        if u.path.startswith("/api/status/"):
            tid = u.path.rsplit("/", 1)[-1]
            with _lock:
                t = _tasks.get(tid)
            if not t:
                return self._json({"error": "任务不存在"}, 404)
            return self._json({
                "id": t["id"], "status": t["status"], "stage": t["stage"],
                "stage_done": t["stage_done"], "stage_total": t["stage_total"],
                "done": t["done"], "node_count": t["node_count"],
                "stats": t["stats"], "error": t.get("error"),
                "result": t["result"]})
        if u.path.startswith("/api/export/"):
            tid = u.path.rsplit("/", 1)[-1]
            with _lock:
                t = _tasks.get(tid)
            if not t or not t.get("result"):
                return self._json({"error": "任务未完成"}, 400)
            kind = q.get("kind", ["singbox"])[0]
            top = int(q.get("top", ["15"])[0])
            winners = t["result"]["all_ranked"][:top]
            if kind == "csv":
                return self._json({"content": _csv_text(winners),
                                   "filename": "nodes.csv"})
            content = _build_config(winners, kind)
            fname = ("top%d_singbox.json" % top if kind == "singbox"
                     else "top%d_clash.yaml" % top)
            return self._json({"content": content, "filename": fname})
        if u.path == "/api/subs":
            return self._json({"subs": _load_subs()})
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        try:
            body = self._body_json()
        except Exception:
            return self._json({"error": "请求体不是合法 JSON"}, 400)

        if u.path == "/api/start":
            src = (body.get("src") or "").strip()
            content = body.get("content")
            if not src and not content:
                return self._json({"error": "请填写订阅链接, 或点「选择本地文件」选节点文件"}, 400)
            if not content and not (src.startswith("http") or os.path.exists(src)):
                return self._json({"error": "订阅无效: 需要 http 链接或存在的本地文件路径"}, 400)
            opts = {
                "keep_cn": bool(body.get("keep_cn", False)),
                "sort_by": body.get("sort_by", "speed"),
                "top_n": int(body.get("top_n", 15)),
                "streams": int(body.get("streams", 4)),
                "batch": int(body.get("batch", 10)),
            }
            try:
                nodes = (engine.load_subscription_text(content) if content
                         else engine.load_subscription(src))
            except Exception as e:
                return self._json({"error": "订阅加载失败: %s" % e}, 400)
            if not nodes:
                return self._json({"error": "订阅里没有可识别的代理节点"}, 400)
            task_id = uuid.uuid4().hex[:12]
            with _lock:
                _tasks[task_id] = {
                    "id": task_id, "status": "running", "stage": "stage0",
                    "stage_done": 0, "stage_total": 0, "done": False,
                    "node_count": len(nodes), "src": src, "opts": opts,
                    "stats": {}, "result": None,
                    "started": time.time(), "updated": time.time()}
            th = threading.Thread(target=_task_loop,
                                  args=(task_id, nodes, opts), daemon=True)
            th.start()
            return self._json({"task_id": task_id, "node_count": len(nodes)})

        if u.path == "/api/subs":
            src = (body.get("src") or "").strip()
            if not src:
                return self._json({"error": "请填写订阅链接"}, 400)
            name = (body.get("name") or src[:40]).strip()
            lst = _load_subs()
            lst.append({"src": src, "name": name,
                        "added": time.strftime("%Y-%m-%d %H:%M")})
            _save_subs(lst)
            return self._json({"subs": lst})

        if u.path.startswith("/api/stop/"):
            tid = u.path.rsplit("/", 1)[-1]
            with _lock:
                t = _tasks.get(tid)
            if t:
                t["status"] = "stopping"
            return self._json({"ok": True})

        if u.path.startswith("/api/refresh_sub/"):
            try:
                i = int(u.path.rsplit("/", 1)[-1])
            except Exception:
                return self._json({"error": "索引无效"}, 400)
            lst = _load_subs()
            if not (0 <= i < len(lst)):
                return self._json({"error": "订阅不存在"}, 404)
            try:
                nodes = engine.load_subscription(lst[i]["src"])
            except Exception as e:
                return self._json({"error": str(e)}, 400)
            return self._json({"count": len(nodes),
                               "preview": [n["tag"][:40] for n in nodes[:5]],
                               "at": time.strftime("%Y-%m-%d %H:%M:%S")})
        self._json({"error": "not found"}, 404)

    def do_DELETE(self):
        u = urlparse(self.path)
        if u.path.startswith("/api/subs/"):
            try:
                i = int(u.path.rsplit("/", 1)[-1])
            except Exception:
                return self._json({"error": "索引无效"}, 400)
            lst = _load_subs()
            if 0 <= i < len(lst):
                del lst[i]
                _save_subs(lst)
            return self._json({"subs": lst})
        self._json({"error": "not found"}, 404)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
    print("节点测速工具已启动: http://127.0.0.1:8765")
    print("按 Ctrl+C 退出")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")


if __name__ == "__main__":
    main()
