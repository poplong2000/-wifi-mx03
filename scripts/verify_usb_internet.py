#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
M03X USB 口上网严格验证

针对本次排查踩过的坑做了硬约束：
  1. 启动即清代理环境变量，杜绝 127.0.0.1 伪造的 HTTP 200
  2. 自动识别 M03X 的 USB 网卡（192.168.2.100），不硬编码 if18
  3. 用 IP_UNICAST_IF 把流量强制绑到该网卡，不可能从 WiFi 溜走
  4. DNS 校验 qid/rcode；HTTP/HTTPS 使用实时解析出的 A 记录
  5. 交叉读取设备流量计数，确认流量真的经过蜂窝 WAN
"""

import os
import sys
import socket
import struct
import time
import random
import ssl
import subprocess
import json
import urllib.request
import urllib.error
import hashlib

# 1) 清代理：宿主注入的代理会把所有 HTTP 请求变成假阳性
for _k in list(os.environ.keys()):
    if _k.lower() in ('http_proxy', 'https_proxy', 'all_proxy', 'ftp_proxy', 'no_proxy'):
        del os.environ[_k]

IP_UNICAST_IF = 31
EXPECT_IP = '192.168.2.100'
GATEWAY = '192.168.2.1'
HERE = os.path.dirname(os.path.abspath(__file__))


def _decode(raw):
    if not raw:
        return ''
    for enc in ('utf-8', 'mbcs'):
        try:
            return raw.decode(enc)
        except Exception:
            pass
    return raw.decode('utf-8', 'replace')


def ps(command, timeout=25):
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
    """
    返回 (接口索引, 识别依据)。
    关键：只认 M03X 的 USB RNDIS 网卡（Remote NDIS based Internet Sharing Device）。
    绝不回退到默认路由——默认路由很可能是 MiFi 的 WiFi，会制造假阳性。
    """
    out, _ = ps("Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and $_.InterfaceDescription -like '*Remote NDIS*' } | Select-Object -ExpandProperty ifIndex")
    for line in out.splitlines():
        if line.strip().isdigit():
            idx = int(line.strip())
            ipout, _ = ps("Get-NetIPAddress -AddressFamily IPv4 -InterfaceIndex %d | Select-Object -ExpandProperty IPAddress" % idx)
            ips = [x.strip() for x in ipout.splitlines() if x.strip()]
            return idx, 'Remote NDIS USB 网卡 IP=%s' % (','.join(ips) or '未取到')

    # 次选：描述不是无线/虚拟适配器，且确实拿到 192.168.2.x 地址
    out, _ = ps("Get-NetIPAddress -AddressFamily IPv4 | Where-Object {$_.IPAddress -like '192.168.2.*'} | Select-Object -ExpandProperty InterfaceIndex")
    for line in out.splitlines():
        if not line.strip().isdigit():
            continue
        idx = int(line.strip())
        desc = adapter_desc(idx)
        if desc and any(k in desc.lower() for k in ('wireless', 'wi-fi', 'wifi', 'wlan', 'bluetooth', 'virtual')):
            continue
        return idx, '192.168.2.x 有线网卡 (%s)' % (desc or '描述未知')

    return 0, '未发现 USB 网卡'


def bound_sock(idx, kind=socket.SOCK_STREAM, timeout=8):
    s = socket.socket(socket.AF_INET, kind)
    if idx:
        try:
            s.setsockopt(socket.IPPROTO_IP, IP_UNICAST_IF, struct.pack('!I', idx))
        except Exception as exc:
            print('  [warn] IP_UNICAST_IF(%s) 失败: %s' % (idx, exc))
    s.settimeout(timeout)
    return s


def skip_name(buf, i):
    while i < len(buf):
        length = buf[i]
        if length == 0:
            return i + 1
        if length & 0xC0 == 0xC0:
            return i + 2
        i += 1 + length
    return i


def dns_query(idx, name, server='223.5.5.5', timeout=6):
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
        raise ValueError('qid 不匹配，疑似劫持/伪造')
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


def http_get(idx, ip, host, port=80, tls=False, want=1200, timeout=12):
    s = bound_sock(idx, socket.SOCK_STREAM, timeout)
    t0 = time.time()
    try:
        s.connect((ip, port))
        if tls:
            s = ssl._create_unverified_context().wrap_socket(s, server_hostname=host)
        req = ('GET / HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n'
               'User-Agent: Mozilla/5.0 M03X-probe\r\n\r\n' % host)
        s.sendall(req.encode('ascii'))
        buf = b''
        while len(buf) < want:
            chunk = s.recv(8192)
            if not chunk:
                break
            buf += chunk
        head = buf.split(b'\r\n')[0].decode('latin1', 'ignore')
        return head, len(buf), (time.time() - t0) * 1000
    finally:
        try:
            s.close()
        except Exception:
            pass


def tcp_check(idx, host, port, timeout=6):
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


def device_counters():
    """用纯 Python 的 Digest 认证读设备流量计数（不依赖 PowerShell 子进程）"""
    base = 'http://192.168.2.1'
    try:
        r = urllib.request.urlopen(urllib.request.Request(base + '/login.cgi'), timeout=8)
        wa = r.headers.get('WWW-Authenticate', '')
    except urllib.error.HTTPError as e:
        wa = e.headers.get('WWW-Authenticate', '')
    except Exception:
        return None

    def md5(s):
        return hashlib.md5(s.encode('utf-8')).hexdigest()

    realm = nonce = qop = None
    for part in wa.replace('Digest ', '').split(','):
        if '=' in part:
            k, v = part.split('=', 1)
            k, v = k.strip(), v.strip().strip('"')
            if k == 'realm': realm = v
            elif k == 'nonce': nonce = v
            elif k == 'qop': qop = v
    if not nonce:
        return None

    nc = '00000001'
    cnonce = md5(str(random.randint(0, 999999)) + str(time.time()))[:16]
    ha1 = md5('admin:%s:admin' % (realm or ''))
    ha2 = md5('GET:/cgi/protected.cgi')
    resp = md5('%s:%s:%s:%s:%s:%s' % (ha1, nonce, nc, cnonce, qop or 'auth', ha2))
    auth = ('Digest username="admin", realm="%s", nonce="%s", uri="/cgi/protected.cgi", '
            'response="%s", qop=%s, nc=%s, cnonce="%s"' %
            (realm or '', nonce, resp, qop or 'auth', nc, cnonce))
    url = '%s/xml_action.cgi?method=get&module=duster&file=json_status_info%d' % (
        base, int(time.time() * 1000))
    try:
        req = urllib.request.Request(url, headers={'Authorization': auth})
        body = urllib.request.urlopen(req, timeout=8).read().decode('utf-8', 'replace')
        j = json.loads(body[body.index('{'):])
        return int(j['tx_byte_all']), int(j['rx_byte_all'])
    except Exception:
        return None


def nic_traffic():
    """读取各网卡累计收发字节：{ifIndex: (rx, tx)}"""
    cmd = ("Get-NetAdapter | ForEach-Object { $s = Get-NetAdapterStatistics -Name $_.Name "
           "-ErrorAction SilentlyContinue; [pscustomobject]@{ idx=$_.ifIndex; name=$_.Name; "
           "rx=[int64]$s.ReceivedBytes; tx=[int64]$s.SentBytes } } | ConvertTo-Json -Compress -Depth 2")
    out, _ = ps(cmd)
    try:
        arr = json.loads(out)
        if isinstance(arr, dict):
            arr = [arr]
        return {int(x['idx']): (int(x['rx']), int(x['tx'])) for x in arr}
    except Exception:
        return {}


def main():
    forced = None
    if '--if' in sys.argv:
        try:
            forced = int(sys.argv[sys.argv.index('--if') + 1])
        except Exception:
            pass
    if forced:
        desc = adapter_desc(forced).lower()
        if any(k in desc for k in ('wireless', 'wi-fi', 'wifi', 'wlan', 'bluetooth', 'virtual')):
            print('[FAIL] --if %d 是无线/虚拟网卡，不能当 USB 口验证' % forced)
            return 2
        idx, how = forced, '命令行指定'
    else:
        idx, how = detect_ifindex()

    print('=== M03X USB 口上网严格验证 ===')
    print('代理环境变量       : 已清除')
    print('M03X 网卡接口索引  : if%s (%s)' % (idx, how))
    if idx:
        print('网卡描述           : %s' % (adapter_desc(idx) or '未知'))
    if not idx:
        print('[FAIL] 未发现 M03X USB 网卡（Remote NDIS based Internet Sharing Device）。')
        print('       请插好 USB 线并确认设备开机；若当前连着 MiFi 的 WiFi，那不算 USB 验证。')
        return 2

    ok_gw, dt = tcp_check(idx, GATEWAY, 80)
    print('设备后台 %s:80  : %s (%.0fms)' % (GATEWAY, 'OK' if ok_gw else 'FAIL', dt))
    if not ok_gw:
        print('[FAIL] 设备后台不可达，USB 链路或设备状态异常')
        return 2

    before = device_counters()
    nic_before = nic_traffic()
    results = []

    print('\n--- DNS (223.5.5.5, 强制走 USB 网卡) ---')
    for name in ('www.baidu.com', 'www.qq.com'):
        try:
            rcode, ips, dt = dns_query(idx, name)
            good = (rcode == 0 and bool(ips))
            print('  %-14s -> %-4s rcode=%d ips=%s (%.0fms)' %
                  (name, 'OK' if good else 'FAIL', rcode, ','.join(ips) or '-', dt))
            results.append(good)
        except Exception as exc:
            print('  %-14s -> FAIL %s' % (name, exc))
            results.append(False)

    print('\n--- HTTP / HTTPS (实时解析 IP，强制走 USB 网卡) ---')
    for name, tls in (('www.baidu.com', False), ('www.qq.com', False), ('www.baidu.com', True)):
        label = 'HTTPS' if tls else 'HTTP'
        try:
            rcode, ips, _ = dns_query(idx, name)
            if not ips:
                print('  %-14s %-5s -> FAIL 无 A 记录' % (name, label))
                results.append(False)
                continue
            head, n, dt = http_get(idx, ips[0], name, 443 if tls else 80, tls=tls)
            good = head.startswith('HTTP/1.1 2') or head.startswith('HTTP/1.1 3')
            print('  %-14s %-5s -> %-4s bytes=%-6d (%.0fms) %s' %
                  (name, label, 'OK' if good else 'FAIL', n, dt, head))
            results.append(good)
        except Exception as exc:
            print('  %-14s %-5s -> FAIL %s' % (name, label, exc.__class__.__name__))
            results.append(False)

    after = device_counters()
    if before and after:
        tx = after[0] - before[0]
        rx = after[1] - before[1]
        print('\n设备蜂窝流量计数变化: tx=%d B  rx=%d B' % (tx, rx))
        if tx > 0 or rx > 0:
            print('  [OK] 流量确实经过设备蜂窝 WAN')
        else:
            print('  [提示] 计数未变化，可能是设备刷新延迟')

    nic_after = nic_traffic()
    if nic_before and nic_after:
        print('\n网卡流量增量对比（决定性证据：USB 涨、WiFi 不涨）')
        usb_tx = usb_rx = wifi_tx = wifi_rx = 0
        for nid in sorted(set(nic_before) & set(nic_after)):
            r0, t0 = nic_before[nid]
            r1, t1 = nic_after[nid]
            drx, dtx = r1 - r0, t1 - t0
            if drx == 0 and dtx == 0:
                continue
            d = adapter_desc(nid).lower()
            if nid == idx:
                tag = 'USB'
                usb_rx, usb_tx = drx, dtx
            elif any(k in d for k in ('wireless', 'wi-fi', 'wifi', 'wlan')):
                tag = 'WiFi'
                wifi_rx, wifi_tx = drx, dtx
            else:
                tag = '其他'
            print('  if%-3d %-4s rx=%-8d tx=%-8d  %s' % (nid, tag, drx, dtx, adapter_desc(nid)))
        if usb_rx + usb_tx > 0 and wifi_rx + wifi_tx == 0:
            print('  [OK] 流量只从 USB 网卡走，WiFi 网卡无增量 —— 未混淆')
        elif usb_rx + usb_tx > 0:
            print('  [提示] USB 有流量，但其它网卡也有增量（可能有后台流量）；DNS/HTTP 已强制绑定 USB')
        else:
            print('  [警告] USB 网卡无流量增量，请检查是否走错网卡')

    passed = sum(1 for r in results if r)
    print('\n=== 结果: %d/%d 项通过 ===' % (passed, len(results)))
    if results and all(results):
        print('[PASS] M03X USB 口可正常上互联网')
        return 0
    print('[FAIL] 仍有项目不通。若刚换机/刚恢复，请完整重启 Windows 后重跑本脚本。')
    return 1


if __name__ == '__main__':
    sys.exit(main())
