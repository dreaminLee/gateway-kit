# {{NAME}}

- 服务名/容器名：`{{SLUG}}`
- 通过外部网络 `gateway` 加入网关
- 实际镜像、上游端口和环境变量按服务修改

启动：

```bash
cp .env.example .env
docker compose up -d
```
