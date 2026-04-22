# 期货行情监控托盘程序 (FM — Futures Monitor)

Windows 系统托盘常驻程序，通过 Go CTP 程序获取 tick 级实时行情；当价格或涨跌幅触发规则时弹窗提醒。

## About (English)

**FM (Futures Monitor)** is a lightweight Windows system-tray application for monitoring Chinese futures markets in real time. A bundled Go subprocess connects to SimNow market-data fronts over the CTP protocol and streams tick data to the Python frontend, which evaluates user-defined alert rules (upper/lower price bounds and percentage moves against yesterday's close) and fires Windows toast notifications when breached. The status window shows live quotes alongside computed K-line bars across multiple timeframes (1m/3m/5m/15m/30m/1h/daily/weekly), with optional backfill from an external history source. Multi-front rotation, auto-reconnect, HTTP proxy tunneling, and graceful shutdown are built in.

Stack: Python + Tkinter + pystray (tray UI) · Go + CTP (market data gateway) · Windows-only.

## 架构

- **Go CTP 程序**（`../trend_analysis/src/iron_ore_ctp`）：负责连接 SimNow 并输出行情
- **Python 托盘程序**（`market_monitor.py`）：负责托盘图标、规则管理、状态窗口与提醒

## 功能特点

- 系统托盘常驻，不打断工作
- Tick 级实时行情（Go CTP + SimNow）
- 支持价格上/下限提醒
- 支持涨跌幅百分比提醒
- 可视化规则配置
- 支持多合约同时监控
- 支持查看提醒记录与实时状态

## 环境要求

### Python 路径

```text
D:\Python\Python311\python.exe
```

### Go 路径

```text
V:\tools\develop\go\go1.25.6.windows-amd64\go\bin\go.exe
```

> 程序已内置该 Go 路径作为候选；若系统 `PATH` 中无 `go.exe`，会自动尝试此路径。

## 安装依赖

```bash
D:\Python\Python311\python.exe -m pip install -r requirements.txt
```

## SimNow 账号

1. 访问 <https://www.simnow.com.cn/>
2. 注册模拟账号
3. 在程序中填写账号与密码

## 运行

```bash
D:\Python\Python311\python.exe market_monitor.py
```

或直接双击：

- `run.bat`（启动）
- `restart.bat`（先退出再启动）

## 托盘菜单

右键托盘图标可见：

- 启动监控
- 停止监控
- CTP 账号
- 配置规则
- 查看状态
- 退出

## 配置说明

配置文件：`monitor_config.json`

- 默认会自动轮询 SimNow 行情前置：
  - `tcp://182.254.243.31:30011`
  - `tcp://182.254.243.31:30012`
  - `tcp://182.254.243.31:30013`
- 若设置环境变量 `CTP_MD_FRONT`，则优先使用该地址；支持逗号分隔多个地址进行轮询。
- 若配置了 `proxy_server`，连接前置时会通过代理隧道出网。
- Tick 数据输出到当前项目目录下 `data/monitor_ticks_*.jsonl`。
- 非日线周期（1m/3m/5m/15m/30m/1h/周）在本地历史不足时，会尝试自动加载外部历史补齐周期开收盘。
- 可通过托盘菜单“切换前置”或配置项 `preferred_front` 指定首选前置。
- `start_minimized` 控制启动行为：
  - `false`：启动时自动打开状态窗口（主窗口）
  - `true`：启动后仅托盘驻留（不自动弹出状态窗口）

## 连接诊断

- 在“查看状态”窗口点击 `连接诊断`，可一键探测前置连通性。
- 会同时检查：
  - 行情前置（MD）直连可达性
  - 交易前置（TD）直连可达性
  - 若配置了 `proxy_server`，额外检查代理 CONNECT 链路
- 诊断结果会显示每个前置的可达/不可达状态与耗时或错误原因，便于快速定位网络、代理或前置侧问题。

```json
{
  "ctp_user": "your_simnow_user",
  "ctp_pass": "your_password",
  "proxy_server": "http://127.0.0.1:2082",
  "enable_external_history": true,
  "preferred_front": "tcp://182.254.243.31:30011",
  "td_front": "tcp://182.254.243.31:30001",
  "start_minimized": false,
  "confirm_exit_on_quit": true,
  "rules": [
    {
      "symbol": "i2605",
      "name": "铁矿石2605",
      "upper_price": 0,
      "lower_price": 0,
      "upper_change_pct": 2.0,
      "lower_change_pct": 2.0,
      "enabled": true
    }
  ]
}
```

## 常用合约示例

| 品种 | 合约示例 | 交易所 |
|---|---|---|
| 铁矿石 | i2605, i2609 | 大商所 |
| 黄金 | au2606, au2612 | 上期所 |
| 铜 | cu2605 | 上期所 |
| 原油 | sc2605 | 上期能源 |

## 注意事项

1. SimNow 仅在交易时段有行情数据
2. 首次运行请先配置 CTP 账号
3. 同一规则默认 60 秒内只提醒一次

## 相关文档

- `PROJECT_ENV.md`：项目环境路径说明
- `WORK_PROGRESS.md`：当前工作进度与下次会话续接说明
- [SimNow 官网](https://www.simnow.com.cn/)
- [github.com/kkqy/ctp-go](https://github.com/kkqy/ctp-go)
