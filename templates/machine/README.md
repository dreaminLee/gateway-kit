# 主机仓库

每台机器一个仓库；gateway-kit 以 submodule 固定在 `gateway-kit/`。

## 初始化

```bash
git submodule add <kit-url> gateway-kit
git submodule update --init --recursive
gateway-kit/bin/gateway init
```

`init` 已存在文件不覆盖。然后编辑：

- `gateway/machine.toml`
- `gateway/machine.local.toml`（忽略，不入库）

## 日常

```bash
./gateway/gateway render
./gateway/gateway up
./gateway/gateway verify
./gateway/gateway down
```

新增服务：

```bash
./gateway/gateway new-service <slug>
```

服务清单在 `gateway/services.d/<slug>.toml`，栈在 `stacks/<slug>/`；把 `.env.example` 复制为 `.env` 后填写。

## 门禁

装了 pre-commit 时使用仓库内 `.pre-commit-config.yaml`；未装时：

```bash
git config core.hooksPath gateway-kit/hooks
```

## 升级与回滚

```bash
git -C gateway-kit fetch --tags
git -C gateway-kit checkout vX.Y.Z
git add gateway-kit
git commit -m "chore(kit): 升级到 vX.Y.Z"
./gateway/gateway render
./gateway/gateway check
./gateway/gateway up
```

回滚生成物：

```bash
cp -a gateway/generated.prev/. gateway/generated/
./gateway/gateway up
```

`gateway/generated/`、`generated.prev/`、`machine.local.toml`、`stacks/*/.env` 都不入库。
