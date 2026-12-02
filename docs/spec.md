# gateway-kit 规格说明（spec）

> 状态：v1 已确认设计。实现与评审以本文件为准。
> 本文不包含任何真实机器名、IP、密钥；主机仓库负责这些值。

## 1. 目标与非目标

### 目标

- 每台机器各跑一个网关，**契约与工具链统一**，服务配置留在各自的主机仓库。
- HTTP 入口支持三种形态，路径原样转给上游：
  - A：`<slug>.<label>.local`
  - B：`<slug>-<label>.local`
  - C：`<label>.local:<port>` 或 `<IP>:<port>`
- mDNS 在局域网发布 A、B 与 `<label>.local`；VPN 侧用 `<VPN_IP>:<port>` 兜底。
- 一份清单渲染出路由、导航页、端口映射、mDNS 名单与防火墙脚本。
- 网关页默认浅色、可切深色；无前端框架、无后端、无 CDN。
- 仓库形态：每台机器一个主机仓库，`gateway-kit` 作为 submodule 被消费。

### 非目标

- 不做跨机聚合页面；每台机器独立。
- 不做服务发现/编排；服务仍由各自的 compose 栈管理。
- 不做公网暴露、ACME、DNS-01。
- TLS 只支持 `tls = "internal"`（Caddy 内部 CA）：要显式开启，客户端逐台装根证书；不做公共 CA、ACME、DNS-01。
- 不实现 `caddy-l4` 实验插件。
- 不要求所有端口经过网关；L4 默认直连，少量可选的 nginx-l4 收口。

## 2. 已确认的决策

| # | 决策 | 理由 |
| --- | --- | --- |
| D1 | HTTP 网关用 **Caddy** | 主机名路由、内置 CA、宿主别名解析、模板短；已有机器在用 |
| D2 | L4 用 **可选 nginx-l4 sidecar**，仅在需要集中管理的机器启用 | 官方镜像、原生 `stream`、可按客户端 IP 做 `allow/deny`；避免实验性 caddy-l4 |
| D3 | 其余 L4 端口用 `direct_ports` 由服务直连 | 端口少且稳定，少一个容器；吞吐类服务不进网关 |
| D4 | TLS 可选：`tls = "internal"`，开启后 A/B 与 C 都走 HTTPS | 内部 CA 免域名；IP 入口靠 `default_sni` 匹配 IP 证书（浏览器对 IP 不发 SNI）；代价是每设备装根证书、证书绑定 `lan_ip` |
| D5 | 网关不重写路径前缀 | 部分应用硬编码根路径；主机名方案更可靠 |
| D6 | 导航页**不做跨机聚合** | 每机独立，避免单点与额外 CORS |
| D7 | 状态点只判定**网络可达** | `no-cors` 读不到 502/401；不引入 sidecar |
| D8 | 导航页**默认浅色**，深色可切换 | 产品偏好；`prefers-color-scheme` 只作初始值 |
| D9 | 导航页**不引入前端框架** | 静态生成 + 少量原生 JS 足够；避免 Node 工具链与离线依赖 |
| D10 | 主机仓库 + `gateway-kit` **submodule** | 配置与实现分离；kit 可独立测试、升级可审阅 |
| D11 | 每个服务一个配置文件 `services.d/<slug>.toml` | 新增服务不产生合并冲突；模板可直接复制 |
| D12 | 机器特定值只进忽略文件 | 无 IP/家目录/密钥入库；pre-commit 拦截 |
| D13 | kit 仓库公开，主机仓库私有（或只留本地） | 公开后 submodule 拉取不需凭据；配置与实现分离 |

## 3. 架构

### 3.1 每机一个网关

```
客户端
  │
  ├─ A/B 主机名 :<http_port> ─┐
  ├─ C 端口 :<p>  ───┼─► Caddy（L7）──► 上游（容器名 / 宿主别名）
  └─ <label>.local ──┘        │
                              └─ 导航页（默认站点）

L4（仅启用的机器）
  :2222 / :50000 / :3478 ─► nginx-l4（stream）──► 上游
```

- Caddy 与 nginx-l4 在**同一个 compose 项目**里，共享 `gateway` 网络；网络由项目创建。
- 没有 `l4` 条目的机器不生成、不启动 nginx-l4。
- 服务栈通过 `networks.gateway.external: true` 加入网络，不发布 HTTP 端口。

### 3.2 三种入口

| 形态 | 地址 | 解析 | 网关监听 | 客户端 |
| --- | --- | --- | --- | --- |
| A | `<slug>.<label>.local` | mDNS | `<http_port>` | macOS / iOS |
| B | `<slug>-<label>.local` | mDNS | `<http_port>` | Windows |
| C | `<label>.local:<port>` / `<IP>:<port>` | mDNS / 无 | `<port>` | Android / Linux / VPN |

- 下文 URL 按 `http_port = 80` 书写；`http_port` 取其它值时，所有入口 URL 补 `:<http_port>`，mDNS 的 A 记录不变（记录不含端口）。
- A/B 由 Caddy 的 `Host` 路由；两者指向同一上游。
- C 由每个服务独立的 `server` 监听端口；`<label>.local` 由 mDNS 提供，IP 永远可用。
- VPN 不发布 mDNS，客户端使用 `<VPN_IP>:<port>`；导航页在 IP 下只显示 C。
- A/B 只在与网关同网段的设备上有效：mDNS 不跨网段，跨网段客户端用 `<IP>:<port>` 或 VPN 地址。
- 上游一律以根路径提供服务，不接受 `/service/` 前缀。

### 3.3 组件职责

| 组件 | 负责 | 不负责 |
| --- | --- | --- |
| Caddy | HTTP 主机名路由、C 端口站点、导航页静态文件、`/health`、可选 TLS | 任何 L4 转发 |
| nginx-l4 | 清单中 `l4` 声明的 TCP/UDP 端口转发、`allow/deny`、stream 日志 | HTTP、导航页、TLS 证书 |
| 主机仓库 | 服务清单、compose 栈、`.env`、本机覆盖、运维记录 | 渲染逻辑、模板 |
| gateway-kit | schema、渲染器、模板、导航页、mDNS、CLI、测试 | 机器名/IP/密钥/服务清单 |

## 4. 仓库模型

### 4.1 主机仓库

```
<host-repo>/
├── gateway-kit/                 # submodule，固定 tag/commit
├── gateway/
│   ├── machine.toml             # 入库：label、engine、l4_engine、tls、mdns
│   ├── machine.local.toml       # 忽略：LAN/VPN IP、宿主别名、CIDR
│   ├── services.d/
│   │   ├── <slug>.toml
│   │   └── ...
│   ├── ports.lock               # 入库：C 形态端口分配结果
│   ├── www/                     # 可选：logo.svg、custom.css
│   ├── generated/               # 忽略：全部渲染产物
│   ├── generated.prev/          # 忽略：上一次的产物，用于回滚
│   └── gateway                  # 薄包装：exec ../gateway-kit/bin/gateway
├── stacks/<slug>/               # compose + .env.example + README
├── docs/
├── .gitmodules
├── .gitignore
└── .pre-commit-config.yaml
```

### 4.2 gateway-kit

```
gateway-kit/
├── bin/gateway                  # CLI 入口
├── hooks/pre-commit             # 宿主未装 pre-commit 时的钩子
├── src/gateway_kit/
│   ├── config.py                # 加载/合并 machine + services.d
│   ├── scaffold.py              # init / new-service
│   ├── validate.py
│   ├── verify.py                # 本地/目标/远端探测
│   ├── timer.py                 # 巡检定时器安装
│   ├── render/
│   │   ├── common.py             # 产物模型、比对、落盘、单代快照
│   │   ├── summary.py
│   │   ├── urls.py
│   │   ├── caddy_l7.py
│   │   ├── nginx_l4.py
│   │   ├── nav.py
│   │   ├── compose.py
│   │   ├── mdns.py
│   │   └── firewall.py
│   ├── mdns.py                  # 发布器（dns-sd / wildcard）
│   └── cli.py
├── templates/
│   ├── machine/                 # 新主机仓库骨架
│   └── service/                 # 新服务骨架
├── assets/
│   ├── www/                     # 导航页模板与静态资源
│   ├── compose/                 # 基础片段（如需要）
│   └── units/                   # systemd user unit 与 LaunchAgent 模板
├── scripts/
│   ├── dev-check.sh
│   ├── install-mdns-macos.sh
│   └── install-mdns-linux.sh
├── tests/
│   ├── fixtures/
│   ├── functional/                # pytest 工具功能测试
│   └── gate/                      # unittest 门禁单测
├── docs/
│   ├── spec.md                    # 本规格
│   └── nav-demo.html              # 导航页预览（mock）
├── pyproject.toml                 # ruff/mypy/basedpyright 配置
├── requirements-dev.txt           # 开发工具版本
└── VERSION
```

### 4.3 submodule 工作流

```bash
git clone <host-repo> && cd <host-repo>
git submodule update --init --recursive
cp gateway/machine.example.toml gateway/machine.toml
cp gateway/machine.local.example.toml gateway/machine.local.toml
gateway render
gateway up
```

升级：

```bash
git -C gateway-kit fetch --tags
git -C gateway-kit checkout v0.x.y
git add gateway-kit
git commit -m "chore(kit): 升级到 v0.x.y"
gateway render
gateway check
gateway up
```

约束：

- 固定 commit，不用 `--remote` 自动跟随；升级是一次显式提交。v0 阶段用 commit 固定，v1 起打 tag。
- kit 主版本号变化必须伴随 `schema` 版本号变化；kit 读到不认识的 `schema` 直接报错并给出迁移提示。
- `.gitattributes` 设 `* text=auto eol=lf`，脚本保持 LF。
- kit 路径不写死：CLI 用 `BASH_SOURCE` 解析自身根目录。
- 主机包装脚本两行，避免依赖 `PATH` 与可执行位：
  `exec bash "$HERE/../gateway-kit/bin/gateway" --config-dir "$HERE" "$@"`。

回滚：

```bash
cp -a gateway/generated.prev/. gateway/generated/
gateway up
```

- 生成的 `compose.yaml`、`Caddyfile`、`nginx.conf`、`nginx/healthcheck.sh`、`firewall.ps1`、`summary.txt` 首行写 `# generated by gateway-kit <version> <commit>`；`index.html` 用 `<!-- generated by gateway-kit <version> -->`；`firewall.expected.txt` 与 `services.json` 不带注释头。
- 每次 `render` 落盘前把现有 `generated/` 整目录复制为 `generated.prev/`，只留一代，不入 git。
- 切 kit tag 前跑一次 `gateway render --check`；切换后先 `gateway render` 更新生成物里的 kit 版本标记，再跑 `gateway check`，确认清单与新版本兼容。
- `gateway render` 是唯一写生成物的命令；`gateway up` 读取当前 `generated/` 并执行 `docker compose up -d --wait --remove-orphans --force-recreate`，不自动渲染。`generated/compose.yaml` 不存在时 `up` 报错并要求先 `render`。每次 `up` 都重建网关容器，L4 长连接会断开。

### 4.4 门禁与巡检

唯一门禁命令是 `gateway check`：schema 校验 + 门禁单测（`tests/gate`，标准库 `unittest`）+ `render --check` 的一致性比对。kit 运行与宿主门禁只依赖标准库，需 Python ≥ 3.11（`tomllib`）；不引入 Makefile 或运行时第三方依赖。工具功能测试在 `tests/functional`，用 pytest 编写，与 ruff、mypy、basedpyright 一起由 `scripts/dev-check.sh` 在 kit 仓库执行；工具版本在 `requirements-dev.txt`，装到仓库内 `.venv`，不进入宿主门禁。

触发点：

- pre-commit 钩子：`repo: local`，`entry` 直接调 `gateway check`，与现有的 gitleaks、no-machine-paths 同一机制。kit 仓库自带的钩子在 `.venv` 存在时改为跑 `scripts/dev-check.sh`（功能测试 + 静态检查 + 门禁单测），否则只跑门禁单测。
- 未装 pre-commit 的机器：`git config core.hooksPath gateway-kit/hooks`，钩子脚本只调 `gateway check`。
- `gateway check` 独立执行；`gateway up` 不调用 `check`，也不隐式 `render`，只应用当前生成物。
- 巡检：systemd user timer（需 `enable-linger`）与 macOS LaunchAgent 定时跑 `gateway check` 与 `gateway verify`，结果写 `generated/report.txt` 与 journald，失败以非 0 退出。`timer install` 与 Linux mDNS 安装脚本都会尝试启用 linger，未生效时打印警告并继续安装/启动 unit；timer 只在用户会话期间运行。覆盖防火墙规则被清、mDNS 进程挂掉、上游改名这类无人提交也会发生的变化。

**linger 的作用与边界**

- 解决的问题：`gateway-kit-mdns.service` 与巡检 timer 都是 systemd user unit。默认最后一个用户会话退出时，systemd 停止 `user@<UID>.service`，mDNS 不再应答，timer 不再运行。`loginctl enable-linger <user>` 让该用户管理器在无登录会话时继续存在，这两个 unit 才能常驻。
- 机制：`enable-linger` 在 `/var/lib/systemd/linger/<user>` 登记用户；systemd 在系统启动时启动对应用户管理器，并在会话结束后保留。它作用于该用户的所有 user unit，不改变 unit 内容。
- 安装：两个安装入口都会尝试 `loginctl enable-linger`，该命令需要 root 或 polkit 授权；非交互 SSH 下通常失败。失败只影响常驻能力，unit 仍会被启用并启动。用 `loginctl show-user <user> -p Linger` 核对，`yes` 表示已常驻。
- 边界一：linger 只覆盖“最后一个会话退出”，不覆盖“发行版停止”。`wsl --shutdown`、Windows 重启或 WSL 未启动时，整个发行版停止，mDNS 与 timer 都不运行；已启用的 unit 在下次 WSL 启动后由 linger 拉起。
- 边界二：linger 不负责启动 WSL。Windows 开机后 WSL 未运行，mDNS 仍不可用；需要 mDNS 常驻时，另配 Windows 启动项或任务计划启动 WSL。
- 边界三：巡检 timer 的 `Persistent=true` 只补跑错过的计划，不保证按时运行；WSL 长时间停机的时段没有巡检。
- 关闭：`loginctl disable-linger <user>`，或停止并禁用对应的 user unit。

### 4.5 CLI 子命令

除 `check` 外的子命令：`render [--check] [--diff]`、`up`、`down`、`verify [--target <IP>] [--external <ssh-host>]`、`mdns serve [--ipv6]`、`init`、`new-service <slug>`、`timer install`。`render` 只写生成物；`up` 应用当前 `generated/` 并强制重建网关容器，要求先生成；`check` 是独立门禁。`init` 在主机仓库根按 `templates/machine/` 生成骨架，已存在的文件不覆盖；`new-service` 按 `templates/service/` 生成清单与栈骨架；`timer install` 安装巡检定时器。退出码：0 通过，1 校验或探测失败，2 用法错误或配置缺失。`--config-dir <dir>` 由主机包装脚本传入，指向主机仓库的 `gateway/`，其余参数原样透传。

## 5. 配置

### 5.1 `gateway/machine.toml`

```toml
schema = 1

[machine]
label     = ""            # 留空 = 运行时推导；建议显式写
engine    = "caddy"       # v1 固定 caddy
l4_engine = "none"        # none | nginx（仅需要 L4 收口的机器设 nginx）
tls       = "off"         # off | internal；internal 需 lan_ip 且客户端装根证书
mdns      = "auto"        # auto | per-name | wildcard | off
http_port = 80
https_port = 443

[nav]
title     = "<label> 服务"
logo      = ""            # 相对 gateway/www/；空则用默认
hosts     = []            # 额外网关页名字，如 ["gateway"]
```

`label` 留空时取主机名推导：macOS 用 `hostname -s`、Linux 用 `hostname`，转小写，非 `[a-z0-9-]` 换成 `-`，截到 63 字节，再按 DNS label 校验。

### 5.2 `gateway/machine.local.toml`（忽略）

```toml
[machine]
lan_ip = "<LAN_IP>"
vpn_ip = "<VPN_IP>"       # 可选，仅验证/文档

[hosts]
# 宿主服务的稳定别名 -> 实际地址；渲染进 extra_hosts
jellyfin-host   = "<LAN_IP>"
everything-host = "<LAN_IP>"

[l4_allow]
lan = ["<LAN_CIDR>"]
vpn = ["<VPN_CIDR>"]

[session_auth]            # auth = "session" 的服务用它
secret = "<32+ 字符随机串>"
ttl    = 604800           # 秒，滑动续期

[session_auth.users]
alice = "pbkdf2_sha256$..."   # 用 gateway auth-hash 生成
```

### 5.3 `gateway/services.d/<slug>.toml`

```toml
[service]
slug     = "gitea"                        # 必须与文件名一致
name     = "Gitea"
desc     = "代码托管"
icon     = "git"                          # 可选，emoji 或内置图标名
upstream = "gitea:3000"                   # 容器名或宿主别名，不得写 IP
port     = 8088                           # 可选：省略时由 ports.lock 分配并沿用
health   = "/"                            # 可选

# 可选：静态前端 + API（路径划分属于服务内部，对外仍是根路径）
# root = "~/Codes/app/web/dist"
# api  = ["/sessions", "/events"]          # 每个前缀渲染为 <prefix>*

# 可选：上游只接受 loopback 来源
# rewrite_host = "127.0.0.1:6806"

# 可选：L4 经 nginx-l4 转发（要求 machine.l4_engine = "nginx"）
# l4 = [{ port = 2222, proto = "tcp", to = "gitea:22" }]
# 端口段：给 port_end，`to` 只写主机名，上游端口取 $server_port
# l4 = [{ port = 52000, port_end = 52100, proto = "udp", to = "coturn" }]

# 可选：服务自己发布的非 HTTP 端口（登记进 summary 与防火墙清单）
# direct_ports = [{ port = 6881, proto = "tcp" }, { port = 6881, proto = "udp" }]

# 访问控制
auth  = "none"                            # none | session（session 需 [session_auth]）

# 导航页
nav   = true                              # false = 隐藏（路由仍有效）

enabled = true
```

### 5.4 校验

- `slug` 合法、唯一、与文件名一致；`upstream` 必含端口且不得是裸 IP；`to` 在带 `port_end` 的条目里只写主机名，其余条目必含端口。
- `port` 可选；显式填写时必须唯一、1–65535，避开 `http_port`/`https_port`/22 与 WSL 临时端口段；省略时按 `ports.lock` 规则分配并沿用。
- `l4` / `direct_ports` / C 形态端口按协议（TCP/UDP）全局唯一；C 形态固定为 TCP，`direct_ports` 的每条按自己的 `proto` 参与。`l4` 带 `port_end` 时区间内每个端口都参与检查，且 `port_end` ≥ `port`。
- `l4` 要求 `machine.l4_engine = "nginx"`；`l4_engine = "none"` 时提示改用 `direct_ports`。
- 同一服务声明 `l4` 与 `direct_ports` 时校验报错；同一台机器的不同服务可分别选 `l4` 或 `direct_ports`，两种并存合法。
- `l4_engine = "nginx"` 但没有 `l4` 条目：合法，不生成/不启动 nginx-l4。
- `tls` 只接受 `off` / `internal`；`internal` 要求 `machine.local.toml` 有 `lan_ip`（IP 入口的证书与 `default_sni` 都按它生成）。
- `root` 必须是已存在目录；`api` 前缀不得重复、不得以 `/` 结尾；每个前缀按 `<prefix>*` 渲染。
- `machine.local.toml` 缺 `[l4_allow]` 节时不渲染 `allow/deny`，`summary.txt` 标注「未配置来源限制」；节存在但 `lan` 与 `vpn` 都是空数组时报错。
- `<slug>`、`<label>`、`<slug>-<label>` 各是单个 DNS label，均不得超过 63 字节（RFC 1035 的 label 长度上限）；超限报错并提示缩短 label。
- `nav.hosts` 每项是小写 DNS label，不得重复、不得等于 `label`、不得与任何服务 `slug` 相同；`<alias>-<label>` 同样受 63 字节限制。别名只增加网关页入口，不产生服务卡片或 C 端口。
- `enabled = false` 不参与产物。

### 5.5 `gateway/ports.lock`

```toml
[ports]
gitea   = 8088
jenkins = 8089
```

- 清单里省略 `port` 时，先取锁文件里的值；锁里没有就从 8000–9999 中排除「锁已占用、显式 `port`、`http_port`/`https_port`/22、本机已监听」后随机取一个，写回锁文件并入库。
- 分配只发生一次：服务增删不改已有条目的端口，链接因此保持稳定。
- 服务删除后条目保留，端口不回收给别的服务；需要回收时手工删条目。
- 分配与写回只发生在 `render`；`render --check` 只读，省略 `port` 且锁中无条目时报错并以非 0 退出，提示先运行 `render` 并提交锁文件。
- `render` 把解析后的 C 形态端口同步进锁：覆盖同一服务的旧条目，显式 `port` 也写入，已删除服务的条目保留；`render --check` 发现锁内容与清单不一致时报错。
- 锁文件与清单冲突（同一端口被两个服务占用、锁里有已删除且要复用的条目）时校验报错。
- 同一服务在不同机器上首次分配可能拿到不同端口；锁文件跟着各自的主机仓库走。

## 6. 渲染与产物

### 6.1 流水线

```
machine.toml + machine.local.toml + services.d/*.toml
        │
        ├─ validate
        ├─ render caddy/l7
        ├─ render nginx/l4（仅 l4_engine=nginx）
        ├─ render nav（index.html + services.json）
        ├─ render compose.yaml
        ├─ render mdns/names.txt
        ├─ render firewall.ps1 + firewall.expected.txt
        └─ render summary.txt
```

`render` 幂等：内容不变不落盘。`render --check` 校验 schema 与生成物，并与磁盘比对：一致返回 0，不一致返回非 0，不写盘。`--diff` 额外打印逐文件差异。`generated/report.txt` 是 verify 的运行时产物，不进入渲染计划，比对与清理时忽略。

### 6.2 产物

| 路径 | 内容 |
| --- | --- |
| `generated/compose.yaml` | Caddy + 可选 nginx-l4；端口、挂载、healthcheck、网络 |
| `generated/caddy/Caddyfile` | 全局选项、默认站点、`import conf.d/*.caddyfile` |
| `generated/caddy/conf.d/<slug>.caddyfile` | A/B 站点、C 端口站点、静态/API、头部改写 |
| `generated/nginx/nginx.conf` | 仅 `stream`：resolver、日志、`include stream.d/*.conf` |
| `generated/nginx/stream.d/<slug>.conf` | 每个 L4 端口一个 server；可选 `allow/deny` |
| `generated/nginx/healthcheck.sh` | 多 TCP 端口时的 nginx-l4 健康检查脚本 |
| `generated/www/index.html` | 导航页（服务清单内联） |
| `generated/www/services.json` | 机器可读入口清单（脚本/外部消费），顶层 `schema` 字段标版本 |
| `generated/mdns/names.txt` | `<label>.local` + 每个服务的 A/B 名字 |
| `generated/firewall.ps1` | WSL 需放行的 TCP/UDP 端口 |
| `generated/firewall.expected.txt` | 应存在的规则清单（协议 + 端口）；firewall.ps1 读取它生成规则 |
| `generated/summary.txt` | 人读的入口与端口一览（A/B/C、l4、direct） |
| `generated/report.txt` | verify 的运行时报告，不参与 render 比对 |

### 6.3 Caddy 生成规则

- 全局：`tls = "off"` 时 `auto_https off`；`tls = "internal"` 时改为 `auto_https disable_redirects` 并写 `default_sni <lan_ip>`（浏览器访问 IP 字面量不发 SNI，没有它握手拿不到证书）。
- 默认站点：`:<http_port>` 提供 `/health` 200（任何 Host）；`<label>.local`、`localhost`、`127.0.0.1`、`nav.hosts` 的 `<alias>.<label>.local` / `<alias>-<label>.local` 与 `machine.local.toml` 里的 LAN/VPN IP 返回导航页（VPN IP 未配置时省略）；其它 Host 返回 404。`localhost` / `127.0.0.1` 只用于本机访问导航页，不加入 mDNS。

```caddyfile
:<http_port> {
	@nav host <label>.local localhost 127.0.0.1 <alias>.<label>.local <alias>-<label>.local <LAN_IP> <VPN_IP>
	handle /health {
		respond "ok" 200
	}
	handle /ca.crt {                    # 仅 tls = internal
		root * /data/caddy/pki/authorities/local
		rewrite * /root.crt
		file_server
	}
	handle @nav {
		root * /srv
		try_files {path} /index.html
		file_server
	}
	handle {
		respond "unknown host" 404
	}
}
```

- A/B（`tls = "internal"` 时地址换成 `https://`、端口取 `https_port`，并加一行 `tls internal`）：

```caddyfile
http://<slug>.<label>.local:<http_port>, http://<slug>-<label>.local:<http_port> {
	log {
		output stderr
	}
	reverse_proxy <upstream>
}
```

- C（`tls = "internal"` 时地址换成 `https://<LAN_IP>:<port>`、`https://127.0.0.1:<port>`、`https://localhost:<port>` 与 `https://<VPN_IP>:<port>`，证书按 IP/主机名签发，并加 `tls internal`）：

```caddyfile
:<port> {
	log {
		output stderr
	}
	reverse_proxy <upstream>
}
```

- `auth = "session"` 的站点把业务 handler 包进一个 `route`：`/_auth/*` 反代到同源鉴权服务，其余请求先向 `/check` 校验；2xx 时把 `Remote-User` 与刷新后的 `Set-Cookie` 带出，否则原样返回 302 到 `/_auth/login?next=<原路径>`。cookie 不带 `Domain`，因此绑定到当前主机（IP 入口也能用，且同一主机的所有端口共享会话）。

- `log` 写三行块：`log { output stderr }` 单行形式会被 Caddyfile 解析器拒绝（`caddy adapt` 报 `Unexpected next token after '{' on same line`）。`http_port = 80` 时 `:<http_port>` 与省略端口等价。

- 公共反代片段，A/B 与 C 站点共用：
  - 普通：`reverse_proxy <upstream>`。
  - `rewrite_host`：`header_up Host` / `Origin` / `Sec-Fetch-Site same-origin`。
  - `root` + `api`：`request_body max_size 32MB`；`@api path <prefix>* ...` 反代并
    `flush_interval -1` + `transport http { read_timeout 0 }`；其余 `try_files {path} /index.html` + `file_server`。
- 站点名与 `<slug>` 的 DNS 标签校验在渲染前完成。

### 6.4 nginx-l4 生成规则

```nginx
# generated/nginx/nginx.conf
user nginx;
worker_processes auto;
error_log /var/log/nginx/error.log notice;
pid /var/run/nginx.pid;
events { worker_connections 1024; }

stream {
    resolver 127.0.0.11 valid=30s ipv6=off;
    log_format l4 '$remote_addr [$time_local] $server_port -> $upstream_addr '
                  '$status $bytes_sent $bytes_received $session_time';
    access_log /dev/stdout l4;

    include /etc/nginx/stream.d/*.conf;
}
```

每个 L4：

```nginx
server {
    listen 2222;
    set $up gitea:22;
    proxy_pass $up;
    proxy_timeout 1h;
    # 可选，来自 machine.local.toml 的 CIDR
    allow <LAN_CIDR>;
    allow <VPN_CIDR>;
    deny all;
}
```

- 上游用变量 + resolver：上游未启动时 nginx 照常启动，连接建立阶段才失败。
- `port_end` 存在时渲染 `listen <port>-<port_end> <proto>;` + `proxy_pass $up:$server_port;`，`to` 只写主机名；可用性按 best-effort 标注。
- `[l4_allow]` 整节缺失时该机器不渲染 `allow/deny`。
- 源 IP：上游看到的是 nginx 容器地址；`allow/deny` 在 Docker/WSL 端口发布下可能看到网关地址，不能保证按真实客户端 IP 生效。
  上游也需要真实 IP 时，仅在上游支持 PROXY protocol 的服务上逐项开启。

### 6.5 compose 生成

```yaml
name: gateway
services:
  caddy:
    image: caddy:2-alpine@sha256:<pin>
    container_name: gateway
    restart: unless-stopped
    ports:
      - "<http_port>:<http_port>"
      # + tls = internal 时 <https_port>:<https_port>
      # + 每个服务的 C 形态端口
    volumes:
      - ./caddy/Caddyfile:/etc/caddy/Caddyfile:ro
      - ./caddy/conf.d:/etc/caddy/conf.d:ro
      - ./www:/srv:ro
      - caddy_data:/data
      - caddy_config:/config
    extra_hosts:
      - "host.docker.internal:host-gateway"
    networks: [gateway]
    healthcheck:
      test: ["CMD", "wget", "-q", "--spider", "http://127.0.0.1:<http_port>/health"]
      interval: 30s
      timeout: 3s
      retries: 3
      start_period: 3s

  nginx-l4:            # 仅 l4_engine=nginx 且有 l4 条目时生成
    image: nginx:alpine@sha256:<pin>
    container_name: gateway-l4
    restart: unless-stopped
    ports:
      - "2222:2222"
      # ...
    volumes:
      - ./nginx/nginx.conf:/etc/nginx/nginx.conf:ro
      - ./nginx/stream.d:/etc/nginx/stream.d:ro
    networks: [gateway]
    healthcheck:
      test: ["CMD-SHELL", "nc -z -w 1 127.0.0.1 2222"]
      interval: 30s
      timeout: 3s
      retries: 3
      start_period: 3s

volumes:
  caddy_data:
  caddy_config:

networks:
  gateway:
    name: gateway
```

- `gateway up` 对当前生成物跑 `docker compose -f generated/compose.yaml up -d --wait --remove-orphans --force-recreate`；它不渲染，`generated/compose.yaml` 不存在时报错（`compose.yaml` 放在 `generated/`，挂载路径相对它解析，写作 `./caddy/Caddyfile`）。`--remove-orphans` 负责在关闭 l4 后清理遗留的 nginx-l4 容器。
- 多端口时 healthcheck 用生成的 `healthcheck.sh` 循环 `nc -z`，避免只检查第一个端口；只有 UDP 端口时脚本以 `nginx -t` 兜底。脚本在 `generated/nginx/healthcheck.sh`，只读挂载后由 `sh` 执行。
- `root` 服务的宿主目录只读挂载到 `/sites/<slug>`；Caddyfile 的 `root` 指令指向容器内该路径。`generated/www` 同时作为 `/srv` 的挂载源。
- nginx-l4 的 `nc -z` 只证明进程在监听：`stream` 先 accept 客户端再连上游，上游未起时该检查仍返回 0。上游可用性由 `verify` 的逐端口探测判定。
- `docker compose down` 会同时停止 Caddy 与 nginx-l4；只维护 HTTP 时用
  `docker compose stop caddy`。

### 6.6 verify

`gateway verify` 输出表格，检查：

- 网关自身 `/health`（`<LAN_IP>:<http_port>` 与 `<label>.local`）。
- `tls = "internal"` 时 A/B 用 `curl --resolve <name>:<https_port>:<base> --cacert <ca.crt>` 探测：连网关本身、SNI 取站点主机名、用内部 CA 校验证书链，因此不依赖观测机的名字解析，也顺带验证证书与主机名匹配。CA 通过 `<LAN_IP>:<http_port>/ca.crt` 取，取不到时退回 `-k`（只判可达）。C 仍按 IP 探测、只判可达。`<label>.local` 无法通过系统 DNS 解析时，用 mDNS 解析出的地址加 Host 头重试，并在结果中标注 via。
- 每个 A/B：`curl -H "Host: ..." http://127.0.0.1:<http_port>/`；200 命中，404 表示该 Host 未声明，502 表示上游未起。
- 每个 C：`curl http://127.0.0.1:<port>/` 或 TCP 连接；端口未声明时连接被拒。
- `auth = "session"` 的入口：302/307（跳登录）与 401 记为通过；其它入口出现 401/302 记为失败。
- 每个 L4：TCP connect（bash `/dev/tcp` 或 `nc`）。UDP 条目没有 TCP 握手，表中标为跳过，不计入失败。
- mDNS：`dns-sd -G v4 <name>`（macOS）；Linux 用标准库向应答机器的 5353 发 A 查询（没装 nss-mdns 时 `getent hosts` 查不到 `.local`），拿到 `<LAN_IP>` 则通过，否则警告。
- 跨机探测（两个入口共用同一套判定）：
  - `--target <IP>`：CLI 直接向该 IP 发起请求，用于在观测机上手动执行。
  - `--external <ssh-host>`：部署机 `ssh <ssh-host> bash -s` 送内联脚本，在观测机上用 `curl`（HTTP）与 `bash /dev/tcp`（TCP）打目标的 `<LAN_IP>`，结果带回本地判定（远端未装 `nc` 时用 `/dev/tcp`）。
  - 观测点约束：与目标 LAN 同网段，且到目标的流量不经代理（装了 TUN 模式代理时，fake-ip 路由会把测量变成代理链路）。
  - 判定：2xx 通过；404 表示 Host 未声明；502 表示上游未起；连接拒绝表示防火墙或端口未发布；超时表示路由或 mDNS。
  - 输出表格每行标出观测点（本机回环 / 观测机 LAN / 观测机 VPN），结论按最差一项聚合。

## 7. 网关页

### 7.1 范围

- 每台机器一个独立页面，**不做跨机聚合**。
- 纯静态、无后端、不鉴权；只读 `generated/www/`。
- 入口：`http://<label>.local/`、`http://<LAN_IP>/`、`http://<VPN_IP>/`；本机可用 `http://localhost/` 与 `http://127.0.0.1/`。`tls = "internal"` 时同一页面也挂在 `https_port` 上。`tls = "internal"` 时导航页仍在 HTTP，服务链接改 `https://`。
- 默认站点同时提供 `/health`（200 `ok`）。

### 7.2 生成

- `index.html` 由 kit 模板渲染，服务清单以
  `<script type="application/json" id="services">` 内联，**运行时不 fetch**。
- `services.json` 同时输出，供脚本/外部消费；页面不依赖它。结构为 `{ "schema": 1, "label": "<label>", "services": [...] }`，新增字段只增不改。
- CSS/JS 内联或同目录，不引用 CDN。
- 主机覆盖：`gateway/www/logo.svg`、`gateway/www/custom.css`；渲染时叠加。
- 标题、logo 来自 `machine.toml` 的 `[nav]`。

### 7.3 卡片

- 图标、名称、描述、状态点。
- 卡片不分组，平铺；`nav = false` 的卡片不渲染。
- 排序两种：名称升序（默认，按 `slug` 比较，避免中英混排的排序歧义）、更新时间从新到旧。更新时间取该服务配置文件最后一次 git 提交时间，不在 git 仓库时用文件 mtime；渲染时写进页面数据，不在清单里手写。日期以 `YYYY-MM-DD` 写进页面数据与 `services.json`：取提交时间的日期部分，非 git 仓库取 mtime 的日期。
- 卡片入口链接的形态由访问方式与探测结果决定；脚本执行后每张卡片只保留一条链接：
  - 从 `<label>.local` 打开 → 同时探测 `<slug>.<label>.local`（多段，芯片 A）与 `<slug>-<label>.local`（单段，芯片 B），取可达的那个；两个都可达取单段（Windows 只认单段），都不可达也取单段。
  - 从 `<LAN_IP>` 打开 → 链接为 `<LAN_IP>:<port>`，芯片 C，证书匹配不报警告。
  - 从 `<VPN_IP>` 打开 → 链接为 `<VPN_IP>:<port>`，芯片 C；该 IP 与证书主体不同，首次访问需在浏览器确认一次。
  - 从 `localhost` / `127.0.0.1` / `[::1]` 打开 → 链接跟随当前访问地址，芯片 C；本机调试不依赖 mDNS。
- 入口链接选择与状态点共用同一次探测：可达为绿，否则为红。A/B 两个候选只有主机名不同，探测都打在服务的 `<port>` 上，比的是名字能否解析；每卡最多 2 个请求，全部指向本机网关。
- 模板把候选地址写进卡片的 `data-*`，并渲染 A、B 两条链接；脚本按探测结果只保留一条。无 JS 时 A、B 两条都保留，由用户自选；IP 访问下脚本把链接改写为 `<IP>:<port>`，该形态在无 JS 时不出现。
- 主题控件是两段式（浅色 / 深色），高亮当前项；默认浅色，`prefers-color-scheme` 只作首次默认值，选择写 `localStorage`。
- 搜索框；键盘可达；移动端单列。
- 无前端框架；原生 HTML/CSS/JS。若未来复杂度上升，再评估 Alpine.js（无构建）。

### 7.4 状态点

- 探测用 `fetch(url, { mode: 'no-cors', cache: 'no-store', signal })`，1.5 秒超时；入口链接选择复用这次结果。
- resolve = 绿（可达）；网络错误 = 红；未执行 = 灰。
- resolve 说明端口能建立连接；`no-cors` 读不到响应码，502/401 也显示绿。卡片右上角的状态文字写「可达」，页面上不单列图例。
- 页面以 HTTPS 打开时，对 HTTP 端口的探测会被 mixed content 拦截：
  `location.protocol === 'https:'` 时跳过，显示「未探测」。
- 不引入服务端探测；需要真实健康时另立项。

### 7.5 安全

- 页面暴露服务清单给同网段；`nav = false` 只隐藏卡片，路由照常可访问。
- 敏感服务应只开 VPN，或依赖服务自身鉴权。
- `services.json` 只含 slug、名称、描述、图标、入口、端口、更新时间与 `nav`，不含密钥。`nav = false` 的服务仍在清单中并标为 false，页面只渲染卡片值为 true 的条目。

### 7.6 视觉规范

颜色用 CSS 变量，浅色为 `:root` 默认值，深色用 `html[data-theme="dark"]` 覆盖：

| 变量 | 浅色 | 深色 | 用途 |
| --- | --- | --- | --- |
| `--bg` | `#f6f7f9` | `#0e1116` | 页面底色 |
| `--card` | `#ffffff` | `#161a21` | 卡片、控件底色 |
| `--fg` | `#171a21` | `#e7eaf0` | 正文、链接 |
| `--muted` | `#5b6472` | `#98a1b0` | 描述、次要信息 |
| `--faint` | `#8b93a3` | `#6b7484` | 页脚、图标箭头 |
| `--line` | `#e5e8ef` | `#232833` | 边框、分隔线 |
| `--chip` | `#eef1f6` | `#1f242e` | 芯片、控件选中态 |
| `--accent` | `#2f6feb` | `#6ea8ff` | 悬停边框 |
| `--ok` | `#1f9d55` | `#3fbf7f` | 可达 |
| `--bad` | `#d64545` | `#ff6b6b` | 不可达 |
| `--idle` | `#a8b0bf` | `#5b6472` | 未探测 |

尺寸与间距：

- 内容区最大宽 1120px，左右内边距 20px；卡片网格 `minmax(min(330px, 100%), 1fr)`，间距 14px；视口 ≤640px 时单列。
- 卡片圆角 14px、内边距 15px、边框 1px `--line`、阴影只做 1px 投影加一层大扩散低透明度。
- 名称 16px/650，描述 13px `--muted`，页脚 12px `--faint`，正文 15px。
- 图标块 34px 见方、圆角 9px、底色 `--chip`；图标用 emoji 或内联 SVG，不引图标库。
- 链接条圆角 9px、内边距 8px 9px、整条可点；芯片 11px 等宽字体，URL 12.5px 等宽。
- 状态点直径 8px，右侧文字 12px；未探测保持 `--idle`，不闪动。
- 控件圆角 9–10px、内边距 6px；下拉框隐藏原生箭头，自绘 6px 折角，距右边框 12px。

## 8. mDNS

### 8.1 名字

- `<label>.local`（机器本身，导航页）
- 每个 `nav.hosts` 别名：`<alias>.<label>.local`、`<alias>-<label>.local`（导航页）
- 每个启用服务：`<slug>.<label>.local`、`<slug>-<label>.local`
- 名单由 `generated/mdns/names.txt` 提供；mDNS 只发布 A 记录，记录里没有端口，A/B 形态的端口取 `http_port`。

`machine.mdns` 四个取值：

| 取值 | 发布行为 | 实现 |
| --- | --- | --- |
| `off` | 不注册任何名字，导航页只给 C 入口 | 无进程 |
| `per-name` | 按 `names.txt` 逐名注册，清单变化后重启发布器 | macOS：`dns-sd -P`，5353 由系统 mDNSResponder 持有 |
| `wildcard` | 应答任意 `<name>.<label>.local` 与 `<name>-<label>.local`，与清单无关 | WSL/Linux：Python 应答器 |
| `auto` | macOS → `per-name`，WSL/Linux → `wildcard` | 默认 |

`wildcard` 下未声明的名字也解析成功，解析结果只说明有人应答，不说明服务在清单里。

IPv6：

- 只发布 A 记录；AAAA 查询返回 NODATA（应答成功、不含记录），客户端立即回退到 A。
- 没有全局 IPv6 前缀时不发 AAAA；拿到全局前缀后再补，ULA 地址不进 AAAA。
- 应答器的 `--ipv6` 开关默认关闭。

### 8.2 macOS

- 用 `dns-sd -P` 逐名注册；5353 由系统 mDNSResponder 持有，不跑通配应答器。
- LaunchAgent 常驻；轮询网卡 IP，变化时重新注册；清单变化时重读。
- 显式发布 `<label>.local`：macOS 的 mDNSResponder 不广播主机名对应的 `.local`，需要自己注册。

### 8.3 WSL / Linux

- 用原生 Python 通配应答器（systemd user unit），应答
  `<name>.<label>.local` 与 `<name>-<label>.local`；需要 `enable-linger`。
- 应答器跑在 WSL 原生进程：Docker Desktop 的容器网络收不到局域网组播。
- WSL 需 mirrored 模式；NAT 模式下组播到不了局域网。
- `<label>.local` 若 Windows 已发布可复用；否则由应答器补发。

### 8.4 VPN

- mDNS 不跨网段；VPN 客户端使用 `<VPN_IP>:<port>`。
- 导航页在 VPN IP 下只显示 C 形态。

### 8.5 验证

- macOS：`dns-sd -G v4 <name>`。
- Linux：装了 nss-mdns 时用 `getent hosts <name>`，或直接向应答机器 5353 发单播 A 查询。
- 通过条件是**另一台设备**解析出 `<LAN_IP>`；`dns-sd -P` 的输出只证明本机提交了注册。

## 9. HTTPS

### 9.1 两个模式

| `tls` | 监听 | 入口 | 客户端要求 |
| --- | --- | --- | --- |
| `off`（默认） | `http_port` + 每个服务一个端口 | `http://` A/B/C | 无 |
| `internal` | `http_port`（导航页）+ `https_port` + 每个服务一个端口 | `https://` A/B/C | 装一次根证书 |

- `internal` 下各服务站点写 `tls internal`；全局 `auto_https` 从 `off` 换成 `disable_redirects`，否则内部 issuer 不签发（实测 `no certificate available`）。
- IP 入口靠 `default_sni <lan_ip>` 兜底：浏览器访问 IP 字面量不发 SNI，没有它握手拿不到证书（实测 `SSL alert number 80`）。证书 SAN 就是该 IP，浏览器校验通过。
- 根证书由导航页站点提供：`http://<LAN_IP>/ca.crt`（文件来自 `/data/caddy/pki/authorities/local/root.crt`）。
- 导航页同时挂在 `https_port`：`https://<LAN_IP>/`、`https://<label>.local/` 等返回同一张页面，避免用户按 https 打开时得到空响应。

### 9.2 约束

- 证书与 `default_sni` 都写死 `lan_ip`：地址变化后 IP 入口会报证书不匹配，导航页对新 IP 返回 404；改 `lan_ip` 后重新 `render` + 重建容器即可恢复。用 DHCP 保留可避免。
- `default_sni` 是全局单值：IP 入口只能覆盖一个 IP。
- 主机名入口的证书与 IP 无关，mDNS 记录变化不影响。
- nginx-l4 不参与 TLS。

### 9.3 明确不做

- 不为 `.local` 申请公网证书；不做 DNS-01。
- 不做 HSTS 与 `http_port`→`https_port` 跳转。

## 10. 安全与运维

### 10.1 凭据

- kit 只约定接口，不管存储与轮换：每个栈一个 `.env`（忽略），仓库只提交 `.env.example`；compose 通过 `env_file` 或 `${VAR}` 引用。
- kit 渲染时不读取、不校验 `.env` 内容；轮换周期、存放位置由各栈自己决定。
- 模板与清单里不得出现明文，gitleaks 在提交前拦截。

### 10.2 机器特定值

- IP、家目录、盘挂载、Windows 用户名只出现在 `machine.local.toml` / `.env` / 忽略的 compose override。
- pre-commit 运行机器值扫描；规则从 `$HOME`、网卡地址推导，不写死真实值。
- 生成物不入库；`render --check` 防止清单与运行配置漂移。

### 10.3 防火墙

- 所有对外端口（`http_port`、`https_port`（internal 时）、C 端口、l4、direct_ports）都要放行。
- WSL mirrored：Windows 侧用 `New-NetFirewallHyperVRule` 放行；Docker 只在容器首次创建时自动加规则，
  后来新增端口不会补。部署后执行 `generated/firewall.ps1`。
- 脚本在 Windows 侧管理员 PowerShell 里运行；WSL 内的 SSH 会话是普通用户（`IsInRole Administrator` 为 False），脚本启动时检查
  `IsInRole Administrator`，不满足就打印提权命令行并退出。
- `generated/firewall.expected.txt` 每行 `<proto> <port>`，按端口升序；`firewall.ps1` 读取同目录的该文件生成规则，格式错误直接退出。
- 规则名固定 `gateway-kit-<proto>-<port>`：`Get-NetFirewallHyperVRule -Name` 命中则 `Remove-` 再 `New-`，
  重复执行结果一致。协议在规则名与 expected 文件中用小写 `tcp` / `udp`。
- 脚本支持 `-WhatIf`；`render` 同时输出 `generated/firewall.expected.txt`，执行后拿它与
  `Get-NetFirewallHyperVRule -Name 'gateway-kit-*'` 的 `LocalPorts` 对比。
- macOS：确认容器运行时把发布端口暴露到 LAN（OrbStack 的 `expose_ports_to_lan`、Docker Desktop 的对应开关）；不需要的端口不要发布。
- Linux：Docker 发布端口走自己的 iptables 链，UFW 规则管不到；以外部连接实测为准。

### 10.4 WSL 已知坑

- mirrored 入站 UDP 不可达；UDP 端口视为 best-effort，WebRTC 走 TURN/TCP。
- WSL 启动时预留 4096 个临时端口；选端口避开 `ip_local_port_range`。
- 监听状态在本机用 `ss -ltn`（Linux）/ `lsof -nP -iTCP -sTCP:LISTEN`（macOS）读；可达结论只从另一台设备的连接结果得出，中间隔着 Windows 防火墙、Docker NAT 与组播边界。
- 新增端口后检查 Hyper-V 防火墙规则。

### 10.5 源 IP

- `direct_ports`：源 IP 可能被 Docker NAT 改写。
- WSL2/Docker 的端口发布可能把源地址改写为 Docker 网关（实测 172.18.0.1）；此时 `allow/deny` 按改写后的地址生效，不能区分真实客户端。需要真实源 IP 时不要依赖 `l4_allow`，改用 VPN 或服务自身鉴权，或另评估 host 网络/ PROXY protocol。
- `l4` 经 nginx-l4：上游看到 nginx 容器 IP；`allow/deny` 受上面的 Docker 源地址改写影响，不能保证按真实客户端 IP 生效。
- 需要上游看到真实 IP 时，仅在上游支持 PROXY protocol 时启用，逐个确认。

### 10.6 运维语义

- `gateway down`：停止 Caddy 与 nginx-l4；`direct_ports` 不受影响。
- 只维护 HTTP：`docker compose stop caddy`，l4 继续工作。
- 只维护 L4：`docker compose stop nginx-l4`，HTTP 继续工作。
- 上游未启动：A/B/C 返回 502；未声明的 Host 返回 404；未声明的端口连接被拒；网关自身 `/health` 仍 200。

### 10.7 日志

- Caddy：每个站点 `log { output stderr }`；`docker compose logs` 可查。
- nginx-l4：`stream` 的 `access_log /dev/stdout`，含客户端地址、上游、字节数、时长。
- 请求明细以容器日志为准；`verify` 覆盖连接层，e2e 覆盖页面交互。

### 10.8 会话鉴权服务

`auth = "session"` 的站点由渲染器生成的 `generated/auth/app.py` 提供鉴权，挂载在各站点的 `/_auth/` 前缀下；Caddy 用 `uri strip_prefix /_auth` 去掉前缀后转发，所以到达服务的是 `/check`、`/login`、`/logout`。服务只依赖标准库，镜像为固定 digest 的 `python:3.12-alpine`，源码只读挂载到 `/app/app.py`。

**接口**

| 方法与路径 | 用途 | 成功 | 失败 |
| --- | --- | --- | --- |
| `GET /check` | Caddy 每个请求的前置校验 | `200` + `Remote-User`；剩余有效期不足一半时附新的 `Set-Cookie` | `302`，`Location: /_auth/login?next=<原路径>` |
| `GET /login` | 登录页，`next` 查询参数回填 | `200 text/html` | — |
| `POST /login` | 表单 `username`、`password`、`next` | `302` 到 `next` + 会话 cookie | `403` 错误页 |
| `GET /logout` | 退出 | `302` 到 `/` + 清除 cookie | — |

**请求头**：`Cookie: app_session=<token>`；`X-Forwarded-Uri`（Caddy 注入，未登录时拼进 `next`）。

**响应头**：

- `Remote-User`：登录用户名，Caddy 写到上游请求头；客户端伪造的同名头会被先删除再覆盖。
- `Set-Cookie: app_session=<token>; Path=/; Max-Age=<ttl>; HttpOnly; SameSite=Lax[; Secure]`
  不带 `Domain`，绑定当前主机；cookie 不区分端口，因此同一主机的所有服务共享一次登录。`Secure` 由 `AUTH_SECURE` 控制，TLS 部署必须开启。

**令牌**：`base64url("<user>|<expiry>|<hmac-sha256(secret, ...)>")`，无状态。

- 滑动续期：`/check` 发现剩余不足 `ttl/2` 时重签并下发，由 Caddy 的手工 `route` 把 2xx 的 `Set-Cookie` 带回浏览器（`forward_auth` 会丢弃该头）。
- 登出只清客户端 cookie，令牌在过期前仍有效；要让全部会话立即失效，换 `AUTH_SECRET`。

**环境变量**：`AUTH_USERS`（逗号分隔的 `用户名:pbkdf2_sha256$...`，用 `gateway auth-hash` 生成）、`AUTH_SECRET`（≥16 字符）、`AUTH_TTL`（默认 604800 秒）、`AUTH_SECURE`（默认 `1`）。

**边界**：不代理业务流量、不接触请求体；口令用 PBKDF2-HMAC-SHA256（20 万次迭代）；登录失败不区分「用户不存在」与「口令错」，也没有失败次数限制——防爆破放在网络层。

## 11. 验收标准

### 功能

- `gateway check` 通过；连续两次 `render` 产物一致（幂等）。
- `gateway up` 返回时 Caddy 与（若启用）nginx-l4 均已监听。
- 从另一台机器：
  - A、B 可访问（观测设备与网关同网段）；
  - C 的 `<label>.local:<port>` 与 `<IP>:<port>` 可访问；
  - VPN 侧 `<VPN_IP>:<port>` 可访问；
  - mDNS 在与网关同网段的 macOS/Windows 设备上可解析。
- 上游停止：对应入口 502；未声明 Host 404、未声明端口连接被拒；网关 `/health` 200。
- `gateway down` 后 HTTP 与 l4 都不再监听；`direct_ports` 仍按服务自身状态。
- 导航页：浅色默认、深色切换持久化；无 JS 时两族链接都显示；
  每卡一个链接：主机名打开取探测到的那条 A/B，IP 打开取 `<IP>:<port>`；状态点只显示「可达」；
  排序可在名称与更新时间之间切换。

### 非功能

- 仓库内无密钥、无真实 IP/家目录/机器名（kit 完全中性；主机仓库只留中性默认值）。
- `gitleaks` 与机器值扫描在 pre-commit 通过。
- 工具功能测试（pytest）覆盖：slug 校验、端口冲突、同一服务 `l4`/`direct_ports` 互斥、
  Caddy/nginx 生成、导航页数据；门禁单测（unittest）覆盖 CLI 契约与 `--check` 幂等。
- 所有镜像固定 tag/digest；Caddy 与 nginx 均为官方镜像。
