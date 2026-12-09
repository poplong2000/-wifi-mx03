#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
M03X USB 口上网自愈守护

目的：应对设备固件偶发的「蜂窝数据面假死」（PDP success=1、后台能开，
但公网不通、设备流量计数不动）。守护进程周期性地用严格方法验证 USB 口
是否真能上网；只有连续多次判定失败、且证据指向蜂窝假死时，才自动分级恢复。

设计原则（避免误杀、避免把设备搞坏）：
  1. 只认 Remote NDIS USB 网卡，绝不拿 WiFi 或默认路由冒充。
  2. 清代理环境变量，杜绝 127.0.0.1 伪造的 HTTP 200。
  3. DNS/HTTP 全部用 IP_UNICAST_IF 绑定 USB 网卡；DNS 校验 qid/rcode。
  4. 交叉读设备蜂窝流量计数：计数不动才判定假死；若计数在涨只是探测失败，
     认定为目标站点问题，不重启设备。
  5. 连续 FAIL_THRESHOLD 次失败才动手，避免网络抖动误判。
  6. 分级恢复：先 wan_set 重拨，无效再 device_restart 固件重启。
  7. 冷却 + 时间窗次数上限，防止频繁重启损伤设备。
  8. logs/guardian.stop 文件存在即优雅退出；不依赖 PowerShell 子进程做判定。

用法：
  python usb_guardian.py            常驻守护
  python usb_guardian.py --once     只检测一轮并打印，用于自检
  python usb_guardian.py --dry-run  检测 + 走恢复流程但下发固件重启时只记录不执行
"""

import os
import sys
import time
import socket
import struct
import random
import ssl
import json
import hashlib
import subprocess
import urllib.request
import urllib.error

# 清代理：宿主注入的代理会把所有 HTTP 请求变成假阳性
for _k in list(os.environ.keys()):
    if _k.lower() in ('http_proxy', 'https_proxy', 'all_proxy', 'ftp_proxy', 'no_proxy'):
        del os.environ[_k]

IP_UNICAST_IF = 31
GATEWAY = '192.168.2.1'
BASE = 'http://192.168.2.1'
DNS_SERVER = '223.5.5.5'

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LOG_DIR = os.path.join(ROOT, 'logs')
LOG_FILE = os.path.join(LOG_DIR, 'guardian.log')
STATE_FILE = os.path.join(LOG_DIR, 'guardian_state.json')
STOP_FILE = os.path.join(LOG_DIR, 'guardian.stop')

CHECK_INTERVAL = 60        # 检测周期（秒）
FAIL_THRESHOLD = 3         # 连续失败几次判定需要恢复
RESTART_WINDOW = 3600      # 固件重启次数统计窗口（秒）
MAX_RESTARTS = 3           # 窗口内最多固件重启次数
COOLDOWN = 300             # 两次恢复动作最小间隔（秒）
WAIT_ONLINE = 90           # 固件重启后等设备上线最长等待（秒）


# ------------------------------------------------------------------ 基础设施
def _ts():
    return time.strftime('%Y-%m-%d %H:%M:%S')


def log(msg):
    line = '[%s] %s' % (_ts(), msg)
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass
    try:
        print(line)
    except Exception:
        pass


def read_state():
    try:
        with open(STATE_FILE, 'r', encoding='utf-8') as f:
            st = json.load(f)
    except Exception:
        st = {}
    st.setdefault('restarts', [])
    st.setdefault('last_recovery', 0)
    return st


def write_state(st):
    # 只保留窗口内的重启记录
    cutoff = time.time() - RESTART_WINDOW
    st['restarts'] = [t for t in st.get('restarts', []) if t > cutoff]
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log('写状态文件失败: %s' % e)


def _decode(raw):
    if not raw:
        return ''
    for enc in ('utf-8', 'mbcs'):
        try:
            return raw.decode(enc)
        except Exception:
            pass
    return raw.decode('utf-8', 'replace')


def ps(command, timeout=20):
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-Command', command],
                           capture_output=True, timeout=timeout)
        return _decode(r.stdout).strip(), _decode(r.stderr).strip()
    except Exception as exc:
        return '', '%s: %s' % (exc.__class__.__name__, exc)


def adapter_desc(idx):
    out, _ = ps("Get-NetAdapter -InterfaceIndex %d -ErrorAction SilentlyContinue | Select-Object -ExpandProperty InterfaceDescription" % idx)
    return out.splitlines()[0].strip() if out else ''


def detect_ifindex():
    """只认 Remote NDIS USB 网卡；绝不回退到默认路由（那可能是 MiFi 的 WiFi）。"""
    out, _ = ps("Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and $_.InterfaceDescription -like '*Remote NDIS*' } | Select-Object -ExpandProperty ifIndex")
    for line in out.splitlines():
        if line.strip().isdigit():
            return int(line.strip()), 'Remote NDIS USB 网卡'
    # 次选：192.168.2.x 的非无线/虚拟有线网卡
    out, _ = ps("Get-NetIPAddress -AddressFamily IPv4 | Where-Object {$_.IPAddress -like '192.168.2.*'} | Select-Object -ExpandProperty InterfaceIndex")
    for line in out.splitlines():
        if not line.strip().isdigit():
            continue
        idx = int(line.strip())
        desc = adapter_desc(idx).lower()
        if desc and any(k in desc for k in ('wireless', 'wi-fi', 'wifi', 'wlan', 'bluetooth', 'virtual')):
            continue
        return idx, '192.168.2.x 有线网卡'
    return 0, '未发现 USB 网卡'


def bound_sock(idx, kind=socket.SOCK_STREAM, timeout=8):
    s = socket.socket(socket.AF_INET, kind)
    if idx:
        try:
            s.setsockopt(socket.IPPROTO_IP, IP_UNICAST_IF, struct.pack('!I', idx))
        except Exception:
            pass
    s.settimeout(timeout)
    return s


# ------------------------------------------------------------------ 网络探测
def skip_name(buf, i):
    while i < len(buf):
        length = buf[i]
        if length == 0:
            return i + 1
        if length & 0xC0 == 0xC0:
            return i + 2
        i += 1 + length
    return i


def dns_query(idx, name, server=DNS_SERVER, timeout=6):
    qid = random.randint(1, 65000)
    q = struct.pack('!HHHHHH', qid, 0x0100, 1, 0, 0, 0)
    for part in name.split('.'):
        q += bytes([len(part)]) + part.encode('ascii')
    q += b'\x00' + struct.pack('!HH', 1, 1)
    s = bound_sock(idx, socket.SOCK_DGRAM, timeout)
    t0 = time.time()
    try:
        s.sendto(q, (server, 53))
        data, _ = s.recvfrom(2048)
    finally:
        s.close()
    dt = (time.time() - t0) * 1000
    if len(data) < 12:
        raise ValueError('响应过短')
    if struct.unpack('!H', data[:2])[0] != qid:
        raise ValueError('qid 不匹配')
    rcode = struct.unpack('!H', data[2:4])[0] & 0xF
    qd = struct.unpack('!H', data[4:6])[0]
    an = struct.unpack('!H', data[6:8])[0]
    i = 12
    for _ in range(qd):
        i = skip_name(data, i) + 4
    ips = []
    for _ in range(an):
        i = skip_name(data, i)
        if i + 10 > len(data):
            break
        rtype, rclass, ttl, rdlen = struct.unpack('!HHIH', data[i:i + 10])
        i += 10
        rdata = data[i:i + rdlen]
        if rtype == 1 and rdlen == 4:
            ips.append('.'.join(str(b) for b in rdata))
        i += rdlen
    return rcode, ips, dt


def http_get(idx, ip, host, port=80, tls=False, timeout=10):
    s = bound_sock(idx, socket.SOCK_STREAM, timeout)
    t0 = time.time()
    try:
        s.connect((ip, port))
        if tls:
            s = ssl._create_unverified_context().wrap_socket(s, server_hostname=host)
        req = ('GET / HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n'
               'User-Agent: M03X-guardian\r\n\r\n' % host)
        s.sendall(req.encode('ascii'))
        head = s.recv(256).decode('latin1', 'ignore')
        return head.split('\r\n')[0], (time.time() - t0) * 1000
    finally:
        try:
            s.close()
        except Exception:
            pass


def tcp_check(idx, host, port, timeout=5):
    s = bound_sock(idx, socket.SOCK_STREAM, timeout)
    t0 = time.time()
    try:
        s.connect((host, port))
        return True, (time.time() - t0) * 1000
    except Exception:
        return False, (time.time() - t0) * 1000
    finally:
        try:
            s.close()
        except Exception:
            pass


# ------------------------------------------------------------------ 后台 Digest API
def _digest_auth():
    try:
        r = urllib.request.urlopen(BASE + '/login.cgi', timeout=8)
        wa = r.headers.get('WWW-Authenticate', '')
    except urllib.error.HTTPError as e:
        wa = e.headers.get('WWW-Authenticate', '')
    except Exception:
        return None
    realm = nonce = qop = None
    for part in wa.replace('Digest ', '').split(','):
        if '=' in part:
            k, v = part.split('=', 1)
            k, v = k.strip(), v.strip().strip('"')
            if k == 'realm':
                realm = v
            elif k == 'nonce':
                nonce = v
            elif k == 'qop':
                qop = v
    if not nonce:
        return None

    def md5(s):
        return hashlib.md5(s.encode('utf-8')).hexdigest()

    nc = '00000001'
    cnonce = md5(str(random.randint(0, 999999)) + str(time.time()))[:16]
    ha1 = md5('admin:%s:admin' % (realm or ''))
    ha2 = md5('GET:/cgi/protected.cgi')
    resp = md5('%s:%s:%s:%s:%s:%s' % (ha1, nonce, nc, cnonce, qop or 'auth', ha2))
    return ('Digest username="admin", realm="%s", nonce="%s", uri="/cgi/protected.cgi", '
            'response="%s", qop=%s, nc=%s, cnonce="%s"' %
            (realm or '', nonce, resp, qop or 'auth', nc, cnonce))


def api_action(method, file, body=''):
    auth = _digest_auth()
    if not auth:
        return False, '无法获取 nonce'
    ts = int(time.time() * 1000)
    url = '%s/xml_action.cgi?method=%s&module=duster&file=json_%s%d' % (BASE, method, file, ts)
    try:
        if method == 'post':
            req = urllib.request.Request(url, data=body.encode('utf-8'),
                                         headers={'Authorization': auth,
                                                  'Content-Type': 'application/json'})
        else:
            req = urllib.request.Request(url, headers={'Authorization': auth})
        resp = urllib.request.urlopen(req, timeout=15).read().decode('utf-8', 'replace')
        return True, resp[:200]
    except Exception as e:
        return False, '%s: %s' % (e.__class__.__name__, e)


def device_counters():
    auth = _digest_auth()
    if not auth:
        return None
    ts = int(time.time() * 1000)
    url = '%s/xml_action.cgi?method=get&module=duster&file=json_status_info%d' % (BASE, ts)
    try:
        req = urllib.request.Request(url, headers={'Authorization': auth})
        body = urllib.request.urlopen(req, timeout=8).read().decode('utf-8', 'replace')
        j = json.loads(body[body.index('{'):])
        return int(j['tx_byte_all']), int(j['rx_byte_all'])
    except Exception:
        return None


# ------------------------------------------------------------------ 一轮探测
def probe(idx):
    """返回 (ok, detail, counter_delta)。counter_delta=None 表示读不到计数。"""
    gw_ok, gw_dt = tcp_check(idx, GATEWAY, 80)
    if not gw_ok:
        return False, '设备后台 %s:80 不可达（USB 链路/设备异常）' % GATEWAY, None

    before = device_counters()
    notes = []
    good = 0
    total = 0
    for name in ('www.baidu.com', 'www.qq.com'):
        total += 1
        try:
            rcode, ips, dt = dns_query(idx, name)
            if rcode == 0 and ips:
                good += 1
                notes.append('DNS %s OK(%dms)' % (name, dt))
            else:
                notes.append('DNS %s FAIL(rcode=%d)' % (name, rcode))
        except Exception as e:
            notes.append('DNS %s ERR(%s)' % (name, e.__class__.__name__))
    for name, tls in (('www.baidu.com', False), ('www.qq.com', False)):
        total += 1
        try:
            rcode, ips, _ = dns_query(idx, name)
            if not ips:
                notes.append('HTTP %s 无A记录' % name)
                continue
            head, dt = http_get(idx, ips[0], name, 443 if tls else 80, tls=tls)
            parts = head.split()
            code = parts[1] if len(parts) > 1 else '?'
            if head.startswith('HTTP/1.1 2') or head.startswith('HTTP/1.1 3'):
                good += 1
                notes.append('HTTP %s %s(%dms)' % (name, code, dt))
            else:
                notes.append('HTTP %s BAD(%s)' % (name, head))
        except Exception as e:
            notes.append('HTTP %s ERR(%s)' % (name, e.__class__.__name__))

    after = device_counters()
    delta = None
    if before and after:
        delta = (after[0] - before[0]) + (after[1] - before[1])

    ok = (good == total)
    return ok, '%d/%d %s' % (good, total, '; '.join(notes)), delta


# ------------------------------------------------------------------ 恢复
def wait_online(timeout=WAIT_ONLINE):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if os.path.exists(STOP_FILE):
            return False
        try:
            urllib.request.urlopen(BASE + '/login.cgi', timeout=3)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                return True
        except Exception:
            pass
        time.sleep(4)
    return False


def can_recover(st):
    now = time.time()
    if now - st.get('last_recovery', 0) < COOLDOWN:
        log('冷却期内（上次恢复 %.0f 秒前），跳过' % (now - st.get('last_recovery', 0)))
        return False
    recent = [t for t in st.get('restarts', []) if t > now - RESTART_WINDOW]
    if len(recent) >= MAX_RESTARTS:
        log('1 小时内固件重启已达 %d 次上限，停止自动恢复（需人工介入）' % len(recent))
        return False
    return True


def recover(st, dry_run=False):
    log('>>> 开始分级恢复（证据：公网不通 + 设备计数不动）')
    st['last_recovery'] = time.time()
    write_state(st)

    log('恢复 1/2: wan_set disabled -> cellular 触发 PDP 重拨')
    api_action('post', 'wan_set', '{"proto":"disabled"}')
    time.sleep(3)
    api_action('post', 'wan_set', '{"proto":"cellular"}')
    time.sleep(10)
    idx, _ = detect_ifindex()
    if idx:
        ok, detail, delta = probe(idx)
        if ok:
            log('<<< 重拨后已恢复上网: %s' % detail)
            return True
        log('重拨后仍不通: %s' % detail)
    else:
        log('重拨后未发现 USB 网卡')

    log('恢复 2/2: device_restart 固件重启（重建模组注册）')
    if dry_run:
        log('[dry-run] 本应下发 device_restart，已跳过')
        return False
    ok, detail = api_action('get', 'device_restart')
    log('device_restart 下发: %s %s' % ('OK' if ok else 'FAIL', detail))
    if not wait_online():
        log('等待设备上线超时（%d 秒）' % WAIT_ONLINE)
        return False
    log('设备已上线，等待 PDP 自动激活 15 秒')
    time.sleep(15)
    st.setdefault('restarts', []).append(time.time())
    write_state(st)
    idx, _ = detect_ifindex()
    if idx:
        ok, detail, delta = probe(idx)
        if ok:
            log('<<< 固件重启后已恢复上网: %s' % detail)
            return True
        log('固件重启后仍不通: %s' % detail)
    else:
        log('固件重启后未发现 USB 网卡')
    return False


# ------------------------------------------------------------------ 主循环
def main():
    args = sys.argv[1:]
    once = '--once' in args
    dry_run = '--dry-run' in args
    os.makedirs(LOG_DIR, exist_ok=True)
    if os.path.exists(STOP_FILE):
        os.remove(STOP_FILE)
    log('=== M03X USB 自愈守护启动 (once=%s dry_run=%s) ===' % (once, dry_run))
    if not once:
        log('参数: 检测间隔=%ds 失败阈值=%d 冷却=%ds 1小时内重启上限=%d' %
            (CHECK_INTERVAL, FAIL_THRESHOLD, COOLDOWN, MAX_RESTARTS))

    st = read_state()
    consecutive = 0

    while True:
        if os.path.exists(STOP_FILE):
            log('检测到 guardian.stop，优雅退出')
            try:
                os.remove(STOP_FILE)
            except Exception:
                pass
            break

        idx, how = detect_ifindex()
        if not idx:
            log('未发现 USB 网卡（%s），本轮跳过' % how)
        else:
            ok, detail, delta = probe(idx)
            if ok:
                if consecutive:
                    log('if%d 恢复健康（此前连续失败 %d 次）' % (idx, consecutive))
                else:
                    log('if%d 健康: %s' % (idx, detail))
                consecutive = 0
            else:
                consecutive += 1
                deltas = '未知' if delta is None else ('%d B' % delta)
                log('if%d 第 %d/%d 次失败: %s | 设备计数增量=%s' %
                    (idx, consecutive, FAIL_THRESHOLD, detail, deltas))
                # 只有「公网不通 + 计数不动」才判定蜂窝假死；计数在涨说明流量在走，
                # 只是探测目标问题，不重启设备。
                if delta is not None and delta > 0:
                    log('设备计数仍在增长，判定为探测目标问题而非假死，不重启设备')
                    consecutive = 0
                elif consecutive >= FAIL_THRESHOLD:
                    if can_recover(st):
                        recover(st, dry_run)
                    consecutive = 0

        if once:
            break
        time.sleep(CHECK_INTERVAL)

    log('=== 守护退出 ===')


if __name__ == '__main__':
    main()
