"""节点测速核心引擎

从实战中提炼的四阶段流水线:
  0. 砍国内/私有 IP (联通移动电信教育网等, 通了也不能翻墙)
  1. TCP 连接预筛 (用 TCP 不用 ICMP: 很多代理禁 ping 但照常服务)
  2. 真代理验证 (经代理请求 gstatic 204, 407/403 全死这)
  3. 并发流下载测速 (模拟视频播放器, 3-6 流并发拉大文件)

关键工程决策:
  - 断点续跑: 每批结果即时存盘, 超 timeout 被杀下次能接着跑
  - 单层线程池: Windows 上嵌套 ThreadPoolExecutor 会静默失效
    (全部返回 0 还不报错, 看起来像"所有节点都死了")
  - cachefly 大文件: speed.cloudflare.com 现在大量回 301/302
"""
import json
import os
import re
import socket
import ssl
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

DOWN_HOST = "cachefly.cachefly.net"
DOWN_PATH = "/10mb.test"
LAT_HOST = "www.gstatic.com"
LAT_PATH = "/generate_204"
GEO_HOSTS = [("ipinfo.io", "/{ip}/json"),
             ("ip-api.com", "/json/{ip}?fields=country,countryCode,city,isp,query&lang=zh-CN")]


# ---------------- 基础工具 ----------------

def _out(d, base, name):
    p = os.path.join(d, base + name)
    return p


def is_private_ip(ip):
    try:
        p = [int(x) for x in ip.split(".")]
    except Exception:
        return True
    if p[0] in (10, 127): return True
    if p[0] == 172 and 16 <= p[1] <= 31: return True
    if p[0] == 192 and p[1] == 168: return True
    return False


def is_cn_ip(ip):
    """粗粒度国内 IP 段判断。国内节点 TCP 20-50ms 但返回 407 或只代理
    白名单内域名, 在延迟榜上是纯噪声。宁可误伤少量国外段。"""
    try:
        a, b = [int(x) for x in ip.split(".")[:2]]
    except Exception:
        return False
    if a in (111, 112, 113, 114, 115, 116, 117, 118, 119, 120, 121,
             122, 123, 124, 125, 218, 219, 220, 221, 222, 223,
             226, 227, 228, 229, 230, 231, 232, 233, 234, 235,
             236, 237, 238, 239):
        return True
    if a in (27, 36, 39, 42, 49, 58, 59, 60, 61, 101, 106, 110, 139,
             140, 141, 144, 150, 153, 159, 171, 175, 180, 182, 183,
             184, 185, 186, 187, 188, 202, 203, 210, 211):
        return True
    if a == 1 and (b <= 31 or b in (202, 204)):
        return True
    if a == 14:
        return True
    if a == 192 and b == 142:
        return True
    if a in (240, 241, 242, 243, 244, 245, 246, 247, 248, 249, 250,
             251, 252, 253):
        return True
    return False


def _parse_clash_yaml(text):
    """解析 Clash/Mihomo YAML: 取 proxies 列表 (不依赖 pyyaml, 手工解析)"""
    nodes = []
    cur = None
    for line in text.splitlines():
        s = line.rstrip()
        st = s.strip()
        if st.startswith("- name:") or st.startswith("-name:"):
            s = st
            if cur:
                nodes.append(cur)
            cur = {"name": s.split(":", 1)[1].strip().strip('"\'')}
        elif cur is not None:
            if st.startswith("server:"):
                cur["server"] = st.split(":", 1)[1].strip().strip('"\'')
            elif st.startswith("port:"):
                try:
                    cur["port"] = int(st.split(":", 1)[1].strip())
                except Exception:
                    pass
            elif st.startswith("type:"):
                cur["type"] = st.split(":", 1)[1].strip()
            elif "tls: true" in st:
                cur["tls"] = True
    if cur:
        nodes.append(cur)
    out = []
    for n in nodes:
        if "server" not in n or "port" not in n:
            continue
        out.append({
            "server": n["server"],
            "port": int(n["port"]),
            "tls": bool(n.get("tls")),
            "tag": n.get("name", "%s:%s" % (n["server"], n["port"])),
        })
    return out


def load_subscription(src):
    """加载订阅: sing-box json 或 Clash yaml (URL 或本地路径), 返回节点列表"""
    if src.startswith("http"):
        urls = [src]
        m = re.match(r"https://([^.]+)\.github\.io/([^/]+)/(.*)", src)
        if m:
            urls.append("https://cdn.jsdelivr.net/gh/%s/%s@main/%s" % m.groups())
        urls.append("https://gh-proxy.com/" + src)
        raw = None
        last_err = None
        for u in urls:
            try:
                req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
                raw = urllib.request.urlopen(req, timeout=25).read()
                break
            except Exception as e:
                last_err = e
        if raw is None:
            raise last_err
    else:
        raw = open(src, "rb").read()
    return load_subscription_text(raw.decode("utf-8", errors="ignore"))


def load_subscription_text(text):
    """从文本内容解析节点 (sing-box json 或 Clash yaml)"""
    try:
        data = json.loads(text)
    except Exception:
        return _parse_clash_yaml(text)
    outs = data.get("outbounds", [])
    nodes = []
    for o in outs:
        if o.get("type") in ("http", "https", "socks"):
            nodes.append({
                "server": o["server"],
                "port": int(o["server_port"]),
                "tls": bool((o.get("tls") or {}).get("enabled")),
                "tag": o.get("tag", "%s:%s" % (o["server"], o["server_port"])),
            })
    return nodes


def dial(node, timeout=6):
    raw = socket.create_connection((node["server"], node["port"]), timeout=timeout)
    if node["tls"]:
        return ssl._create_unverified_context().wrap_socket(
            raw, server_hostname=node["server"])
    return raw


# ---------------- 测速各阶段 ----------------

def tcp_latency(node, timeout=3.5):
    t0 = time.perf_counter()
    try:
        with socket.create_connection((node["server"], node["port"]), timeout=timeout):
            return round((time.perf_counter() - t0) * 1000, 1)
    except Exception:
        return None


def proxy_check(node, timeout=8):
    """代理验证 + 全握手延迟 (TCP+TLS+GET+首字节)"""
    s = None
    t0 = time.perf_counter()
    try:
        s = dial(node, timeout=timeout)
        s.settimeout(timeout)
        s.sendall(("GET http://%s%s HTTP/1.1\r\nHost: %s\r\nUser-Agent: Mozilla/5.0\r\nConnection: close\r\n\r\n"
                   % (LAT_HOST, LAT_PATH, LAT_HOST)).encode())
        first = s.recv(1024)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        if not first:
            return None
        line = first.split(b"\r\n")[0].decode(errors="ignore")
        if " 200" in line or " 204" in line:
            return ms
        return None
    except Exception:
        return None
    finally:
        try:
            if s: s.close()
        except Exception:
            pass


def _one_stream(node, dur):
    s = None
    try:
        s = dial(node, timeout=6)
        s.settimeout(8)
        s.sendall(("GET http://%s%s HTTP/1.1\r\nHost: %s\r\nUser-Agent: Mozilla/5.0\r\nConnection: close\r\n\r\n"
                   % (DOWN_HOST, DOWN_PATH, DOWN_HOST)).encode())
        first = s.recv(8192)
        if not first:
            return 0
        if b"200" not in first.split(b"\r\n")[0][:12]:
            return 0
        idx = first.find(b"\r\n\r\n")
        total = len(first) - (idx + 4) if idx >= 0 else len(first)
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < dur:
            try:
                c = s.recv(65536)
            except socket.timeout:
                break
            if not c:
                break
            total += len(c)
        return max(total, 0)
    except Exception:
        return 0
    finally:
        try:
            if s: s.close()
        except Exception:
            pass


def throughput(node, streams=4, dur=2.0):
    """并发流下载速度 (KB/s) — 单层线程池, 不嵌套"""
    with ThreadPoolExecutor(max_workers=streams) as pool:
        futs = [pool.submit(_one_stream, node, dur) for _ in range(streams)]
    return round(sum(f.result() for f in futs) / dur / 1024, 1)


def geo_via_proxy(node):
    """通过节点自身查地理 (本机直连 geoip 被墙干扰)"""
    for host, tpl in GEO_HOSTS:
        try:
            s = dial(node)
            s.settimeout(12)
            path = tpl.format(ip=node["server"])
            req = ("GET http://%s%s HTTP/1.1\r\nHost: %s\r\nUser-Agent: Mozilla/5.0\r\nConnection: close\r\n\r\n"
                   % (host, path, host)).encode()
            s.sendall(req)
            buf = b""
            while len(buf) < 3000:
                try:
                    c = s.recv(4096)
                except socket.timeout:
                    break
                if not c:
                    break
                buf += c
            s.close()
            m = re.search(r"\{.*\}", buf.decode(errors="ignore"), re.S)
            if m:
                d = json.loads(m.group(0))
                cc = d.get("countryCode") or d.get("country")
                if cc:
                    return cc, d.get("city"), d.get("org") or d.get("isp")
        except Exception:
            pass
    return None, None, None


def geo_direct_batch(nodes):
    """本机直连 ip-api 批量查服务器 IP 归属 (中文国家/城市)。
    查的是节点服务器本身的位置, 不需要经代理绕一圈, 更稳。"""
    ips = []
    seen = set()
    for n in nodes:
        ip = n["server"]
        if ip not in seen:
            seen.add(ip)
            ips.append(ip)
    out = {}
    for i in range(0, len(ips), 100):
        chunk = ips[i:i + 100]
        try:
            body = json.dumps([{"query": ip, "fields": "status,country,countryCode,city,isp,query", "lang": "zh-CN"} for ip in chunk]).encode()
            req = urllib.request.Request(
                "http://ip-api.com/batch", data=body,
                headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
            data = json.loads(urllib.request.urlopen(req, timeout=20).read().decode())
            for d in data:
                if d.get("status") == "success":
                    out[d["query"]] = (d.get("countryCode") or d.get("country"),
                                       d.get("city") or "", d.get("isp") or "")
        except Exception:
            pass
    return out


# ---------------- 流水线编排 (带断点续跑) ----------------

def run_pipeline(nodes, opts, progress_cb=None, state_file=None):
    """opts: keep_cn, sort_by ('speed'|'latency'), top_n, streams, batch

    progress_cb(stage, done, total, extra) 上报进度
    state_file: JSON 断点文件, 每批写入, 重启可接着跑
    返回最终 winners 列表
    """
    keep_cn = opts.get("keep_cn", False)
    sort_by = opts.get("sort_by", "speed")
    top_n = int(opts.get("top_n", 15))
    streams = int(opts.get("streams", 4))
    batch = int(opts.get("batch", 10))

    def emit(stage, done, total, extra=None):
        if progress_cb:
            progress_cb(stage, done, total, extra or {})

    # 阶段0: 砍国内
    pool = [dict(n) for n in nodes if not is_private_ip(n["server"])]
    if not keep_cn:
        pool = [n for n in pool if not is_cn_ip(n["server"])]
        emit("stage0", len(nodes) - len(pool), len(nodes), {"dropped": len(nodes) - len(pool)})
    else:
        emit("stage0", 0, len(nodes))
    emit("stage0_done", len(pool), len(nodes))

    # 断点续跑: 已测节点 key
    done_keys = set()
    results = []
    if state_file and os.path.exists(state_file):
        try:
            saved = json.load(open(state_file, encoding="utf-8"))
            results = saved.get("results", [])
            done_keys = {(r["server"], r["port"]) for r in results}
        except Exception:
            pass

    # 阶段1: TCP 预筛
    todo = [n for n in pool if (n["server"], n["port"]) not in done_keys]
    emit("stage1", 0, len(todo))
    alive = []
    t0 = time.time()
    B1 = 100
    for i in range(0, len(todo), B1):
        b = todo[i:i + B1]
        with ThreadPoolExecutor(max_workers=200) as ex:
            lats = list(ex.map(tcp_latency, b))
        for n, l in zip(b, lats):
            if l is not None:
                alive.append(dict(n, tcp_ms=l))
        emit("stage1", min(i + B1, len(todo)), len(todo))

    # 阶段2: 代理验证
    emit("stage2", 0, len(alive))
    good = []
    B2 = 60
    for i in range(0, len(alive), B2):
        b = alive[i:i + B2]
        with ThreadPoolExecutor(max_workers=60) as ex:
            res = list(ex.map(proxy_check, b))
        for n, l in zip(b, res):
            if l is not None:
                good.append(dict(n, lat_ms=l))
        emit("stage2", min(i + B2, len(alive)), len(alive))

    # 延迟模式: 先按延迟取前 top_n*3, 只给这些测速 (快, 且不因速度低被刷掉)
    if sort_by == "latency":
        good.sort(key=lambda r: r.get("lat_ms", 9999))
        cand = good[:top_n * 3]
        emit("stage3", 0, len(cand))
        results = []
        for i in range(0, len(cand), batch):
            b = cand[i:i + batch]
            with ThreadPoolExecutor(max_workers=batch) as ex:
                speeds = list(ex.map(lambda n: throughput(n, streams), b))
            for n, sp in zip(b, speeds):
                results.append(dict(n, kbps=sp))
            emit("stage3", len(results), len(cand))
        ok = sorted(results, key=lambda r: r.get("lat_ms", 9999))
        needs_geo = ok
        direct = geo_direct_batch(needs_geo)
        missing = [r for r in needs_geo if r["server"] not in direct]
        if missing:
            with ThreadPoolExecutor(max_workers=15) as ex:
                geos = list(ex.map(geo_via_proxy, missing))
            for r, g in zip(missing, geos):
                if g[0]:
                    direct[r["server"]] = g
        for r in needs_geo:
            g = direct.get(r["server"], (None, None, None))
            r["country"], r["city"], r["isp"] = g[0] or "?", g[1] or "", g[2] or ""
        return {"total_nodes": len(nodes), "after_cn_filter": len(pool),
                "tcp_alive": len(alive), "proxy_ok": len(good),
                "with_speed": len(ok), "winners": ok[:top_n], "all_ranked": ok,
                "elapsed_sec": round(time.time() - t0, 1)}

    # 阶段3: 并发测速 (断点续跑粒度 = 单个节点)
    todo3 = [n for n in good if (n["server"], n["port"]) not in done_keys]
    emit("stage3", len(results), len(good), {"resumed": len(results)})
    for i in range(0, len(todo3), batch):
        b = todo3[i:i + batch]
        with ThreadPoolExecutor(max_workers=batch) as ex:
            speeds = list(ex.map(lambda n: throughput(n, streams), b))
        for n, sp in zip(b, speeds):
            n2 = dict(n)
            n2["kbps"] = sp
            results.append(n2)
        emit("stage3", len(results), len(good))
        if state_file:
            try:
                json.dump({"results": results},
                          open(state_file, "w", encoding="utf-8"),
                          ensure_ascii=False)
            except Exception:
                pass

    # 合并去重
    seen = set()
    merged = []
    for r in results:
        k = (r["server"], r["port"])
        if k in seen:
            continue
        seen.add(k)
        merged.append(r)

    ok = [r for r in merged if r.get("kbps", 0) > 1]
    if sort_by == "latency":
        ok.sort(key=lambda r: (r.get("lat_ms", 9999), -r.get("kbps", 0)))
    else:
        ok.sort(key=lambda r: (-r.get("kbps", 0), r.get("lat_ms", 9999)))

    # 地理校正 (覆盖全部可导出节点, 名字要带国家/位置)
    needs_geo = ok[:top_n * 3]
    direct = geo_direct_batch(needs_geo)
    missing = [r for r in needs_geo if r["server"] not in direct]
    if missing:
        with ThreadPoolExecutor(max_workers=15) as ex:
            geos = list(ex.map(geo_via_proxy, missing))
        for r, g in zip(missing, geos):
            if g[0]:
                direct[r["server"]] = g
    for r in needs_geo:
        g = direct.get(r["server"], (None, None, None))
        r["country"], r["city"], r["isp"] = g[0] or "?", g[1] or "", g[2] or ""

    final = ok[:top_n * 3]  # 多留一些便于前端展示
    return {"total_nodes": len(nodes), "after_cn_filter": len(pool),
            "tcp_alive": len(alive), "proxy_ok": len(good),
            "with_speed": len(ok), "winners": final[:top_n], "all_ranked": final,
            "elapsed_sec": round(time.time() - t0, 1)}
