# gateway-kit 实施计划

> 行为规则、配置语义与验收判据以《gateway-kit 规格说明》为准。本文件只记录实施顺序、阶段交付、依赖与出口条件。

## 起点

- 仓库现有规格、导航页 mock 和提交信息、pre-commit 两个钩子；`bin/gateway` 未创建，pre-commit 里的门禁调用当前不执行。
- `core.hooksPath` 已指向 `.githooks`。
- 本机验证环境为 macOS + Docker 29.8.2 + Python 3.15.2，系统自带 `dns-sd`。
- Caddy 与 nginx 官方镜像用于语法验证；首次拉取需要联网授权，之后复用本地镜像。

## 阶段表

| 阶段 | 内容 | 依赖 | 规模 |
| --- | --- | --- | --- |
| P0 | CLI 入口、包骨架、版本串 | — | S |
| P1 | 配置加载、校验、端口锁 | P0 | M |
| P2 | 渲染框架与门禁骨架 | P1 | M |
| P3 | L7 渲染、compose、起停 | P2 | L |
| P4 | 导航页与机器可读清单 | P2 | M |
| P5 | L4 | P3 | M |
| P6 | 防火墙与端口登记 | P3 | S |
| P7 | mDNS 发布 | P2 | M |
| P8 | verify、巡检、测试收口 | P3–P7 | M |
| P9 | 主机与服务模板 | P3–P8 | S |
| P10 | 真机验收与 v1.0.0 | 全部 | M |

## 阶段细节

### P0 脚手架与命令契约

- 工作：`bin/gateway` 解析自身目录后执行 `python3 -m gateway_kit.cli` 并透传参数；`gateway_kit` 包与 `render` 子包骨架；`VERSION`；退出码约定；版本串支持环境变量覆盖，供快照固定。
- 出口：`bin/gateway --version` 有输出；空主机目录下 `check` 报缺少清单并返回非 0；`python3 -m unittest discover -s tests/gate -t .` 可跑；`bin/gateway` 可执行后 pre-commit 真实调用门禁。

### P1 配置层

- 工作：`config` 合并机器配置、本机覆盖、服务清单与锁文件；`validate` 逐条实现规格的校验清单；`ports` 处理分配与写回；`tests/fixtures` 建含 L4 区间、`rewrite_host`、`root+api` 的主机样本。
- 测试用 192.0.2.0/24 等文档地址；分配相关用例注入固定监听集合与固定随机源，不读开发机状态。
- 出口：每条校验规则至少一个用例；锁文件与显式端口冲突、L4 区间重叠、同一服务 `l4`/`direct_ports` 互斥各有反例；仓库内 fixture 能完整解析并断言关键字段。

### P2 渲染框架

- 工作：产物模型、首行标记、按文件类型的行尾、内存比对、只写变化文件、单代快照与回滚、`--check`/`--diff`、`summary.txt`、锁同步；渲染器功能测试放 `tests/functional`（pytest），门禁快照放 `tests/gate`（unittest）。
- 出口：连续两次渲染第二次零写入；手改产物后门禁失败并能定位文件；上一版整目录可回滚；固定版本串后快照稳定；`render --check` 通过后宿主 `gateway check` 能跑完。

### P3 L7 与起停

- 工作：Caddy 生成（默认站点、A/B、C、静态与 API、头部改写、日志块）；compose 生成（固定镜像、端口、挂载、别名、健康检查）；`summary`；`up`/`down`。
- 出口：渲染的 Caddyfile 经官方镜像 `caddy adapt` 通过；compose 经 `docker compose config` 通过；fixture 主机 up 后三种入口实测符合规格，上游停止时的返回码符合规格；重复 up 不重建容器。

### P4 导航页

- 工作：`nav` 生成内联清单的页面与机器可读清单；更新时间取自服务配置的 git 历史，非 git 环境取 mtime；静态资源叠加；前端从 mock 接真实数据，保留搜索、排序、主题、键盘与移动端行为。
- 出口：断言卡片候选、无 JS 与 IP 访问两种形态、隐藏卡片过滤；浏览器实测主题持久化、链接选择与状态点；页面运行时不请求清单。

### P5 L4

- 工作：nginx `stream` 配置生成（固定端口与区间、变量上游、来源限制、日志）；compose 追加 sidecar 与多端口健康检查脚本；`summary` 标注区间为 best-effort。
- 出口：渲染配置经官方镜像 `nginx -t` 通过；compose 经 `docker compose config` 通过；TCP/UDP 上游穿通；多端口健康检查为 healthy；停 sidecar 不影响 HTTP。

### P6 防火墙

- 工作：Windows 侧脚本（管理员检查、`-WhatIf`、固定规则名、先删后建）与期望规则清单；直连端口登记进 `summary` 与清单。
- 出口：期望清单与配置展开集合一致；脚本结构断言覆盖重复执行；真机执行留到 P10。

### P7 mDNS

- 工作：名字清单生成；发布器的逐名注册与通配应答两种实现、模式切换；AAAA 前缀探测与 NODATA；安装脚本；systemd user unit 与 LaunchAgent 模板；网卡变化后重注册。
- 出口：单测构造查询并解析应答、覆盖 AAAA 的 NODATA；macOS 本机注册后系统工具能解析；跨设备解析留到 P10。

### P8 verify 与巡检

- 工作：`verify` 的本地、指定目标、远端观测三种探测；带观测点的表格与最差项聚合；mDNS 检查的双平台实现；`report.txt`（render 忽略）；systemd timer 与 LaunchAgent 的 `timer install`；补齐功能测试。
- 出口：运行中的 fixture 网关全绿；停上游、错 Host、关端口各产生规格规定的判定；远端观测结果与本地一致；定时任务失败时非 0 退出。

### P9 模板与发布

- 工作：主机仓库模板（忽略规则、示例配置、薄包装、pre-commit、submodule 说明）；服务模板（清单与栈骨架、外部网络、环境变量示例）；`init`/`new-service`/`timer install`；首个 tag。
- 出口：临时目录从零走完初始化、渲染、起停、门禁；submodule 升级与回滚演练通过；`init` 重跑不覆盖已有文件。

### P10 验收

- 工作：按规格的验收清单在 macOS 与 WSL 两类主机执行，观测设备覆盖另一台同网段机器与 VPN 客户端；Windows 侧执行防火墙脚本并与期望清单核对。
- 出口：验收条目逐条有命令与输出；失败项修完重跑门禁；打 v1.0.0。

## 并行与提交

```
P0 → P1 → P2 → P3 ─┬→ P5 → P8 ─┐
                   ├→ P6 ───────┤
                   └→ P4 ───────┴→ P9 → P10
          P7（P2 后独立）─────────┘
```

每阶段一个提交：

| 阶段 | 提交信息首行 |
| --- | --- |
| P0 | `feat(cli): 加入 CLI 入口与包骨架` |
| P1 | `feat(config): 加入配置加载、校验与端口锁` |
| P2 | `feat(render): 加入渲染框架与门禁骨架` |
| P3 | `feat(caddy): 加入 L7 渲染与 compose 起停` |
| P4 | `feat(nav): 加入导航页与机器可读清单` |
| P5 | `feat(l4): 加入 nginx stream 渲染` |
| P6 | `feat(firewall): 加入防火墙脚本与端口登记` |
| P7 | `feat(mdns): 加入发布器与安装脚本` |
| P8 | `feat(verify): 加入探测、巡检与测试收口` |
| P9 | `feat(templates): 加入主机与服务模板` |
| P10 | `docs: 记录真机验收结果` |

## 风险

- 页面数据含服务配置的 git 提交日期：主机仓库改动服务文件后必须重新渲染，否则门禁报差异；日期取不到的仓库退化为 mtime，生成物在文件被触碰后会变化。
- mDNS 注册、Windows 防火墙、WSL mirrored 行为只能在真机确认；P7 与 P10 之前这些项不记为已验证。
- 生成的 Windows 脚本用 CRLF，产物比对按字节，渲染器需按文件类型处理行尾。
- 官方镜像 digest 在首次定版时确定，升级镜像需要显式提交新 digest 并重跑语法验证。
