# 零一活页部署

正式地址：<https://print.01aiedu.com/>。源码：<https://github.com/XiaoSiKe/01-huoye>。

## 运行结构

- 阿里云 ECS：`47.106.14.254`；DNS 为 `print` 的 A 记录。
- 应用：`/opt/01-huoye/current`，发布版本放 `/opt/01-huoye/releases/<提交号>`。
- 独立 Python 环境：`/opt/01-huoye/venv`，运行用户 `01huoye`。
- systemd：`01-huoye.service`；应用仅监听 `127.0.0.1:8840`。
- Nginx：`/etc/nginx/conf.d/023-01-huoye.conf` 与 `/etc/nginx/snippets/01-huoye-proxy.conf`。
- HTTPS 证书：`/etc/letsencrypt/live/print.01aiedu.com/`；ACME 目录 `/var/lib/01-huoye/acme`。

配置样本位于 [deploy](deploy/)。部署只操作上述独立资源。同机社区、Shadow、建筑图谱和其他网站使用各自的发布流程。

## 安装

服务器需要 Python 3.10+、Python venv、Nginx 和 Certbot。在独立虚拟环境安装 `requirements.txt`，将应用、静态文件、`src/pdfcore`、示例、模型和许可证复制到新的发布目录。目录由管理员持有、运行用户只读；不上传本机 `.venv`、`node_modules` 或 `static/local-instance.json`。

先设置域名解析，以仅包含 80 端口与 ACME 路径的临时配置申请证书；证书签发后安装完整 Nginx 配置和 systemd 单元：

```sh
certbot certonly --webroot -w /var/lib/01-huoye/acme -d print.01aiedu.com
install -m 0644 deploy/01-huoye.service /etc/systemd/system/01-huoye.service
install -m 0644 deploy/01-huoye-proxy.conf /etc/nginx/snippets/01-huoye-proxy.conf
install -m 0644 deploy/nginx.conf /etc/nginx/conf.d/023-01-huoye.conf
systemctl daemon-reload
systemctl enable --now 01-huoye.service
nginx -t && systemctl reload nginx
```

公共模式必须显式指定 `--public-origin https://print.01aiedu.com`，不会改为监听公网网卡，不允许任意 Host 或跨站写入。Certbot 沿用服务器的定时续期；将 `deploy/01-huoye-cert-reload.sh` 以 0755 安装到 `/etc/letsencrypt/renewal-hooks/deploy/01-huoye.sh`，只在本域名证书续期成功后检查并平滑加载 Nginx。

## 发布与回退

本机与 GitHub 检查通过后，将已提交源码打包到独立版本目录，安装锁定依赖，先执行服务器端接口与引擎测试，再把 `current` 原子切换到该目录并重启 `01-huoye.service`。失败时将 `current` 切回前一版本、重启并复核健康接口。保留前一版目录供回退。

重启会清空仍在编辑的内存会话；更新前应选择低访问时段。此服务不保存用户 PDF、编辑历史或账户数据库，不提供跨重启恢复。

```sh
systemctl status 01-huoye.service --no-pager
curl -fsS --resolve print.01aiedu.com:443:127.0.0.1 https://print.01aiedu.com/api/health
journalctl -u 01-huoye.service -n 50 --no-pager
```

## 在线容量

单份文档上限 20 MB、200 页；4 份同时打开的文档；每份撤销历史最多 16 个快照、合计 32 MB。闲置 30 分钟后清理。Word / 正文每次最多转换 30 页，转换同一时间只执行一份，忙时返回可读提示，不排队积压文档快照。用户可以下载本机版处理更大的文档。

systemd 限制服务及转换子进程的总内存为 640 MB、CPU 为一个核。达到系统资源上限可能触发服务重启，用户需重新打开并恢复已导出的副本。公共站点适合轻量共享使用。

上传和 API 响应关闭 Nginx 缓冲，避免上传正文落入 Nginx 临时文件。业务访问日志只记录路径，不记录含文档会话标识的查询串；系统仍保留常规网络访问与错误日志。
