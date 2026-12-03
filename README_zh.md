# VPN Gate Render 转发接口（测试版）

本服务只从官方地址 `https://www.vpngate.net/cn/` 抓取 VPN Gate 列表，不接受任意 URL 参数，因此不是开放代理。抓取所有可解析的 L2TP/IPsec 节点后，按速度从高到低排序并返回前 15 条；速度相同则保持 VPN Gate 源列表顺序。JSON 提供 `sortOrder: speed-desc` 标记，同时包含速度、运行天数 `uptimeDays` 和源列表位置 `sourceRank`。`/servers` 返回 JSON，`/servers?refresh=1` 尝试立即刷新（强制刷新至少间隔 30 秒）。失败时会返回最近一次成功结果或随项目附带的 `servers.json` 备用列表，并以 `sourceStatus` 标记数据状态。

## Render 部署

1. 把本目录源码放进一个 GitHub 仓库（不要放任何密码、令牌或个人隐私文件）。
2. Render Dashboard → **New +** → **Blueprint**，连接该仓库并确认使用 `render.yaml`。
3. 部署完成后测试：
   - `https://你的服务.onrender.com/health`
   - `https://你的服务.onrender.com/servers`
   - `https://你的服务.onrender.com/servers?refresh=1`
4. JSON 中 `sourceStatus` 为 `live` 表示刚从 VPN Gate 抓取；`cached` 表示使用缓存；`stale-cache` 或 `stale-fallback` 表示源站抓取失败，使用旧数据。

Render 免费 Web Service 闲置后会休眠，首次访问可能较慢。VPN Gate 也可能限制云服务 IP；若部署后返回 `stale-fallback`，说明 Render 暂时无法正常抓取官方页面。此时保留原来的 JSON/Pages 回退源，不要把这个接口作为唯一数据源。

## 本地验证

```bash
python -m pip install -r requirements.txt
python app.py
```

然后访问 `http://127.0.0.1:10000/servers`。

## 安全和使用说明

- 本服务固定抓取 VPN Gate 官方页面，不提供通用 URL 代理功能。
- 返回的数据是 VPN Gate 公共中继列表，服务器可用性会变化；Ping 等状态也不是连通性保证。
- 免费 Render 实例可能休眠、重启；进程缓存会丢失，随后会重新抓取或退回备用 JSON。
- 不要将公共 VPN Gate 中继用于敏感流量。
