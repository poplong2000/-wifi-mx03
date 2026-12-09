#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
安装 / 卸载 M03X USB 自愈守护的开机自启（启动文件夹方式，非计划任务）。

用法：
  python autostart.py install    安装开机自启
  python autostart.py uninstall  卸载开机自启
  python autostart.py status     查看当前状态

原理：把当前 kit 的绝对路径写进一个启动项 BAT，放到 Windows 启动文件夹；
开机登录后由它用 pythonw 静默拉起 usb_guardian.py。换新机把整个 kit 拷过去，
重新执行一次 install 即可（路径自动更新）。
"""

import os
import sys
import sysconfig

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARDIAN = os.path.join(KIT, 'scripts', 'usb_guardian.py')

STARTUP = os.path.join(os.environ.get('APPDATA', ''), 'Microsoft', 'Windows',
                       'Start Menu', 'Programs', 'Startup')
TASK_NAME = 'M03X_USB_Guardian.bat'
TASK_PATH = os.path.join(STARTUP, TASK_NAME) if STARTUP else ''


def pythonw():
    """优先 pythonw.exe（无黑窗口），没有则退回 python.exe。"""
    exe = sys.executable
    candidate = os.path.join(os.path.dirname(exe), 'pythonw.exe')
    if os.path.exists(candidate):
        return candidate
    try:
        p = sysconfig.get_path('scripts')
        c = os.path.join(os.path.dirname(p), 'pythonw.exe')
        if os.path.exists(c):
            return c
    except Exception:
        pass
    return exe


def launch_bat_body():
    return (
        '@echo off\r\n'
        'chcp 65001 >nul\r\n'
        'start "" /min "%s" "%s"\r\n'
    ) % (pythonw(), GUARDIAN)


def install():
    if not TASK_PATH:
        print('[FAIL] 找不到启动文件夹（APPDATA 未设置）')
        return 1
    if not os.path.exists(GUARDIAN):
        print('[FAIL] 找不到守护脚本: %s' % GUARDIAN)
        return 1
    os.makedirs(STARTUP, exist_ok=True)
    # utf-8-sig = 带 BOM，保证中文路径在 cmd 下正确
    with open(TASK_PATH, 'w', encoding='utf-8-sig') as f:
        f.write(launch_bat_body())
    print('[OK] 已安装开机自启: %s' % TASK_PATH)
    print('     守护脚本: %s' % GUARDIAN)
    print('     下次登录 Windows 后自动运行；也可双击 启动守护.bat 立即开始。')
    return 0


def uninstall():
    if TASK_PATH and os.path.exists(TASK_PATH):
        os.remove(TASK_PATH)
        print('[OK] 已卸载开机自启: %s' % TASK_PATH)
    else:
        print('[i] 未发现启动项，无需卸载')
    stop = os.path.join(KIT, 'logs', 'guardian.stop')
    try:
        os.makedirs(os.path.dirname(stop), exist_ok=True)
        with open(stop, 'w') as f:
            f.write('stop')
        print('[OK] 已发送停止信号；守护最多 60 秒后退出')
    except Exception as e:
        print('[warn] 写停止信号失败: %s' % e)
    return 0


def status():
    installed = bool(TASK_PATH and os.path.exists(TASK_PATH))
    print('开机自启   : %s' % ('已安装' if installed else '未安装'))
    print('启动项路径 : %s' % (TASK_PATH or '-'))
    print('守护脚本   : %s (%s)' % (GUARDIAN, '存在' if os.path.exists(GUARDIAN) else '缺失'))
    log = os.path.join(KIT, 'logs', 'guardian.log')
    if os.path.exists(log):
        with open(log, 'r', encoding='utf-8', errors='replace') as f:
            lines = f.readlines()
        print('最近日志   :')
        for ln in lines[-5:]:
            print('  ' + ln.rstrip())
    else:
        print('最近日志   : 无')
    return 0


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'status'
    if cmd == 'install':
        sys.exit(install())
    elif cmd == 'uninstall':
        sys.exit(uninstall())
    else:
        sys.exit(status())
