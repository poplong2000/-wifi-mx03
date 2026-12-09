# -wifi-mx03
波导 / 广猫 M03X（USB VID_1286 / PID_4E3D，硬件 LBF2A_N20，固件 LBF2AKAS00836_N20_MD_LED_V003）
--------
M03X 随身 WiFi — 新机 USB 上网快速恢复包
适用设备：波导 / 广猫 M03X（USB VID_1286 / PID_4E3D，硬件 LBF2A_N20，固件 LBF2AKAS00836_N20_MD_LED_V003）
目标：换一台 Windows 电脑后，插 USB 口让电脑经 M03X 上互联网，并且用不会被代理伪造结果骗到的方式验收。
整理日期：2026-12-09
0. 先看结论
这台设备不需要刷机、不需要改 IMEI、不需要自定义驱动、不需要 PPP 拨号。
遇到“完全不通”有两种不同故障，处理方式不同（2026-12-09 已验证）：
- 故障 A — 电脑侧 / 路由卡死：完整重启 Windows 即可恢复。
- 故障 B — 设备蜂窝数据面假死：PDP 显示 success=1、有 IP，但公网全不通、设备流量计数纹丝不动。重启设备和重启电脑都没用。此时必须用 scripts\force_pdp_redial.ps1 强制重拨蜂窝；连 PDP 都救不回来时，用 device_restart 固件重启重建模组注册（本次就是靠这一步恢复的，成功拿到真实 IPv6 地址）。
所以新机流程是：
1. 插 USB，确认网卡拿到 192.168.2.100
2. 关闭系统代理（WinINET）
3. 核对设备状态（SIM / APN / PDP / SN）
4. 用本包脚本严格验证
5. 不通时按第 4.5 节的故障树处理（先重启电脑 → 再强制重拨蜂窝 → 最后固件重启）
关于「能否从根上解决」
固件层面根治不了：查证过设备后台没有掉线自动重拨/看门狗开关，只有固件升级入口；这台 ASR1803 也没有可用的去控固件（无 M03X 专包、网络 AT/SSH/telnet 全关、拆机 TTL 需硬件+管理员权限+对应批次固件）。社区对 ASR 方案的结论是去控后仍可能被掐线级限速，无解。所以假死的根在固件，改不掉。
但可以让它不再打扰你：本包新增 usb_guardian.py 自愈守护——开机后台运行，定期严格验证 USB 口；只有连续多次判定"公网不通且设备计数不动"（真·蜂窝假死）才自动分级恢复（先重拨、再固件重启），并写日志。网络正常时它什么都不做。强烈建议装上（见第 7 节）。
同时改掉诱因：尽量别用电源键重启设备，需要恢复时让守护自动处理；确实要手动就用脚本。
1. 改动清单：哪些要做、哪些不要做
项目
新机是否要做
怎么做
说明
USB 网卡驱动
不要额外装
插上即可，Windows 自带 RNDIS 驱动
期望 192.168.2.100，网关 192.168.2.1；不要用 m03x_modem.inf
关闭系统代理（WinINET）
建议必做
运行 scripts\set_proxy_off.ps1
否则浏览器可能走代理，出现“假 200”
使用外置卡（SIM=2）
按你的卡配置
见 scripts\mifi_api.ps1 用法
当前已是外置卡；不要盲目切卡，先核对
APN = cmnet
通常不用动
后台自动 APN
已确认 cmnet 是标准公网 APN，改它无效
SN 原厂值
仅异常时
scripts\sn_restore.ps1
原厂 MF21C240xxxxxx，已恢复，正常不用跑
完整重启 Windows
卡死时必做
开始菜单重启，或 shutdown /r /t 0
上次真正的修复动作；只重启设备不算
testsigning + 自定义 Modem INF
不要做
—
死路：PPP 的 IPCP 被对端固件拒绝，装驱动也过不了
开机自启拨号脚本
不要做
—
上次已删除；留着只会每次开机跑一次失败脚本
用 WiFi 结果当 USB 结果
不要
—
本任务只认 USB 口，验证脚本会强制绑定 USB 网卡
2. 新机五步操作
下面的命令都在本文件夹根目录执行（Git Bash / PowerShell 均可执行对应命令）。
第 1 步：插 USB，确认网卡
powershell -NoProfile -Command "Get-NetAdapter | Where-Object {$_.InterfaceDescription -like '*Remote NDIS*'} | Select-Object ifIndex,Name,InterfaceDescription,Status | Format-List"
powershell -NoProfile -Command "Get-NetIPAddress -AddressFamily IPv4 | Where-Object {$_.IPAddress -like '192.168.2.*'} | Format-Table InterfaceIndex,IPAddress"
期望：网卡描述含 Remote NDIS based Internet Sharing Device、状态 Up，地址为 192.168.2.x（上次是 .100，后来也见过 .200，都正常），接口索引是某个数字（不一定还是 18）。
注意：如果 WLAN 正连着 MiFi-D32C，那是WiFi，不是 USB。验证脚本发现不了 Remote NDIS 网卡时会直接失败，不会拿 WiFi 冒充 USB。
再确认默认路由下一跳是 192.168.2.1：
powershell -NoProfile -Command "Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Format-Table InterfaceIndex,NextHop,RouteMetric"
第 2 步：关闭系统代理
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/set_proxy_off.ps1
只把 ProxyEnable 置 0，保留原有代理地址配置，随时可改回。
第 3 步：核对设备状态
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check_device.ps1
重点看这几行：
- SIM: current_sim_id=2, sole_sim_id=2 → 外置卡在用
- APN: cmnet
- PDP: success=1, ipv4=10.x → PDP 已激活（10 段是运营商 NAT，正常）
- SN: MF21C2405xxxxxxxxx → 原厂值；只有不是这个值才跑 scripts/sn_restore.ps1
第 4 步：严格验证（先跑，不通再走故障树）
python scripts/verify_usb_internet.py
看到全部 [PASS] 就完成，不需要重启任何东西。
第 4.5 步：故障树（验证不通时按顺序做）
① 先完整重启 Windows（对付电脑侧路由卡死）
shutdown /r /t 0
重启后等 1–2 分钟再跑验证。只重启随身 WiFi 设备不够。
② 还不行 → 强制重拨蜂窝（对付设备 PDP 假死）
以管理员身份打开 PowerShell，在脚本目录执行：
.\scripts\force_pdp_redial.ps1
脚本会 wan_set disabled → wan_set cellular 触发真正重拨，并打印新的 WAN IP。若 IP 变了仍不通，继续 ③。
③ 还不行 → 设备固件重启 + 模组重注册（本次实测有效）
.\scripts\force_pdp_redial.ps1 -FirmwareRestart
这会下发 device_restart，让设备重建模组注册与 PDP。等 30–60 秒设备上线、PDP 自动激活（可再跑第 3 步核对），然后重新验证。本次正是靠这一步恢复了 USB 上网，并拿到真实 IPv6 全球地址。
尽量不要用 AT 直接 AT+CFUN=0：本次实测该命令会让模组掉线且 AT+CFUN=1 恢复超时，最终仍需 device_restart 才能救回。固件重启是更安全的一条路。
第 5 步：严格验证（复核）
python scripts/verify_usb_internet.py
没装 Python 就用 py -3 scripts/verify_usb_internet.py。
也可以直接双击根目录的 一键检查.bat（会依次做设备状态检查 + 上网验证，日志写到 logs\）。
看到全部 [PASS] 即完成。
3. 验证脚本为什么可信
verify_usb_internet.py 针对本次踩过的坑做了硬约束：
1. 启动即清代理：删除进程内 HTTP_PROXY / HTTPS_PROXY / ALL_PROXY 等环境变量，杜绝 127.0.0.1 伪造的 HTTP 200。
2. 自动识别 M03X USB 网卡：按 Remote NDIS based Internet Sharing Device 网卡描述找接口索引，不硬编码 if18，也绝不回退到默认路由（默认路由可能是 MiFi 的 WiFi）。找不到就明确报错，避免拿 WiFi 结果冒充 USB。
3. 强制绑定出口：用 IP_UNICAST_IF 把 DNS、TCP、TLS 全部绑到这块网卡，流量不可能从 WiFi 溜走。
4. DNS 真校验：核对 qid 与 rcode，解析出 A 记录；HTTP/HTTPS 用实时解析出的 IP，不用失效的固定 IP。
5. 设备侧交叉验证：读取后台 tx_byte_all / rx_byte_all，确认流量确实经过蜂窝 WAN。
上次误导我们的旧百度 IP（180.101.50.242 / 220.181.38.148）已失效，本包不再使用。
4. 常见坑
现象
原因
处理
浏览器能开但脚本不通
浏览器走了代理
跑第 2 步关 WinINET；脚本自身已清代理
curl 返回 200 但设备流量计数不动
宿主注入的代理环境变量伪造
用本包脚本，或手工 env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY ...
脚本报“未发现 USB 网卡”
USB 线没插 / 设备未开机 / 设备处于 WiFi 直连模式
插好 USB，确认设备枚举出 Remote NDIS 网卡；连着 MiFi 的 WiFi 不算
换机后接口索引变了
不再是 if18
脚本按网卡描述自动识别，不要照抄 18
重启设备后还是不通
电脑侧路由卡死
完整重启 Windows
重启电脑 + 重启设备都不通，PDP 却显示 success=1、流量计数不动
设备蜂窝数据面假死（故障 B）
跑 force_pdp_redial.ps1，无效再加 -FirmwareRestart
AT AT+CFUN=0 后设备掉线、CFUN=1 超时
模组进入飞行模式未恢复
用 mifi_api.ps1 -Method get -File device_restart 固件重启救回
切卡后掉线、AT+CPIN? 报 CME ERROR 10
指定到无卡的卡槽
立即用 mifi_api.ps1 锁回有卡的卡：{"sole_sim_id":"0","switch_mode":"1"}
想起上次装的 drivers / 启动项
都是失败路径的遗留
新机不要复制；老机可删 M03X_auto_dial.bat 与 ppp_* 脚本
5. 文件清单
m03x-newpc-kit-20261209/
├── README_新机快速恢复.md        ← 本文件
├── 一键检查.bat                  ← 双击做设备检查 + 上网验证
├── 守护-安装自启.bat             ← 安装开机自愈守护（强烈建议）
├── 守护-卸载自启.bat             ← 卸载开机自启
├── 守护-立即启动.bat             ← 立即后台启动守护
├── 守护-停止.bat                 ← 发送停止信号
├── scripts/
│   ├── usb_guardian.py           ← 自愈守护主程序（自动检测+分级恢复）
│   ├── autostart.py              ← 开机自启安装/卸载/状态
│   ├── check_device.ps1          ← 设备状态速查（封装后台 API）
│   ├── mifi_api.ps1              ← 后台 Digest API 调用工具
│   ├── force_pdp_redial.ps1      ← 蜂窝数据面假死时强制重拨/固件重启（手动用）
│   ├── set_proxy_off.ps1         ← 关闭 WinINET 系统代理
│   ├── verify_usb_internet.py    ← 严格上网验证（自动识别网卡 + 绕代理）
│   └── sn_restore.ps1            ← SN 恢复（仅异常时用，默认别跑）
├── docs/
│   ├── M03X随身WiFi上网排查与修复报告.docx  ← 完整背景与证据链
│   └── M03X_USB上网验证报告.docx            ← 一页验证结果
└── logs/                         ← 一键检查 + 守护日志
后台 API 用法示例（切卡等）
# 读状态
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/mifi_api.ps1 -Method get -File mss_support_info
# 指定外置卡（谨慎，先确认卡在位）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/mifi_api.ps1 -Method post -File mss_support_set -Body '{"sole_sim_id":"2","switch_mode":"1"}'
后台地址 http://192.168.2.1，账号 admin / admin。
6. 一句话总结
新机别折腾驱动和拨号：插 USB → 关代理 → 核对状态 → 跑验证脚本；装上守护后，假死会自愈，不用再手动救。
7. 自愈守护（强烈建议安装）
解决"重启设备后会不会又断网"的问题。固件缺陷改不掉，但守护能把恢复自动化。
安装（开机自动运行，启动文件夹方式，非计划任务）
双击根目录的 守护-安装自启.bat。它把当前 kit 的绝对路径写进启动项，下次登录 Windows 后静默启动。换新机把整个文件夹拷过去，重新双击一次即可（路径自动更新）。
想立刻开始（不用重启电脑）：双击 守护-立即启动.bat。
暂停/卸载：双击 守护-卸载自启.bat（会同时发停止信号，守护 60 秒内退出）。
临时停一下：双击 守护-停止.bat，再双击"立即启动"恢复。
它怎么判断"该不该动手"
守护只在同时满足以下条件时才自动恢复，避免误伤：
1. 连续 3 次检测失败（每 60 秒一次，约 3 分钟）；
2. 只认 Remote NDIS 的 USB 网卡，且设备后台能开；
3. 设备蜂窝流量计数增量 = 0（数据真的没走）；
4. 若计数仍在增长，只判定为"目标网站问题"，不重启设备。
恢复是分级、限流的：先 wan_set 重拨，无效再 device_restart 固件重启；两次恢复间隔至少 5 分钟，1 小时内固件重启最多 3 次，防止反复重启损伤设备。
日志与自检
- 运行日志：logs\guardian.log（每次检测/恢复都有时间戳）
- 状态记录：logs\guardian_state.json（重启次数、上次恢复时间）
- 自检一轮：命令行执行 python scripts/usb_guardian.py --once
- 演练恢复流程但不真正下发固件重启：python scripts/usb_guardian.py --dry-run
参数调整
在 scripts\usb_guardian.py 顶部配置区可改：CHECK_INTERVAL（检测间隔）、FAIL_THRESHOLD（连续失败阈值）、COOLDOWN（冷却时间）、MAX_RESTARTS（每小时重启上限）。
