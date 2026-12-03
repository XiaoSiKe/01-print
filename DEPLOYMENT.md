# 零一活页部署

正式地址：<https://print.01aiedu.com/>。源码：<https://github.com/XiaoSiKe/01-print>。

## 运行结构

- 阿里云 ECS：`47.106.14.254`；DNS 为 `print` 的 A 记录。
- 应用：`/opt/01-huoye/current`，发布版本放 `/opt/01-huoye/releases/<提交号>`。
- 每个发布版本自带 `.venv`，运行用户 `01huoye`；旧版 `/opt/01-huoye/venv` 留作首次升级回退。
- systemd：`01-huoye.service`；应用仅监听 `127.0.0.1:8840`。
- Nginx：`/etc/nginx/conf.d/023-01-huoye.conf` 与 `/etc/nginx/snippets/01-huoye-proxy.conf`。
- HTTPS 证书：`/etc/letsencrypt/live/print.01aiedu.com/`；ACME 目录 `/var/lib/01-huoye/acme`。

仓库名称为 `01-print`；服务器沿用已有的 `01-huoye` 资源名称，避免改名影响现有服务与证书。配置样本位于 [deploy](deploy/)。服务器原字体库的默认目录是 `/var/lib/01-huoye/fonts`，独立于发布目录。部署只操作上述独立资源。同机社区、Shadow、建筑图谱和其他网站使用各自的发布流程。

## 安装

服务器支持 Python 3.10 或以上版本，新安装建议使用 Python 3.12。还需 Python venv、Nginx 和 Certbot。在发布目录的 `.venv` 安装 `requirements.txt`，将应用、静态文件、`src/pdfcore`、示例和完整的 `resources/` 目录复制到新的发布目录，其中包含 OCR 模型、字体和许可证。目录由管理员持有，运行用户只读。本机的 `.venv`、`node_modules` 和 `static/local-instance.json` 留在本机。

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

## 后台原字体库

管理员可在 `/var/lib/01-huoye/fonts` 放入已获准用于本服务并嵌入客户 PDF 的 TTF、OTF 或 TTC。运行账户只读，字库无需随应用发布，也没有公开上传或下载接口。单文件最多 32 MB，目录为平级结构。用不同文件名保存各版本，服务会按字体内部名称、版本和共有字形寻找可验证的原版。放入或用原子重命名替换文件后，下次匹配即可生效。测试或自定义部署可用 `--font-dir` 指定其他私有目录。

```sh
install -d -o root -g 01huoye -m 0750 /var/lib/01-huoye/fonts
# 将已授权文件安装在此目录，归属 root:01huoye、权限 0640。
# 记录来源、版本和 SHA-256。原始字体文件不要提交到开源仓库。
```

原字体途径包括 PDF 内嵌字形、后台已授权字体，以及能通过原字形比对的随附开源 Noto 字体。通过后只把本次用到的字形写入导出 PDF；无法核验时，「只用原字体」会保留原文。

## 发布与回退

工作流 [ci.yml](.github/workflows/ci.yml) 对 PR 运行后端和浏览器测试；只有 `main` push 且测试通过后才执行 `production` 部署。部署任务互斥，不取消运行中的部署。PR 和普通分支不切换生产。

初始化一次：将 [release.sh](deploy/release.sh) 以 0755 安装为 `/usr/local/sbin/01-print-deploy`，由 root 持有；为 GitHub Actions 生成独立 SSH 密钥。服务器 `authorized_keys` 用 `restrict,command="/usr/local/sbin/01-print-deploy"` 限制此密钥，只允许发布命令。仓库配置 `PRINT_DEPLOY_KEY`、`PRINT_DEPLOY_KNOWN_HOSTS`、`PRINT_DEPLOY_HOST` 三个 Actions secrets，known_hosts 取自已核对的服务器主机公钥。私钥不进入仓库。

脚本只接受 40 位提交 SHA，获取 `01-print/main` 后核对 SHA，拒绝过期候选。源码从该提交打包到独立发布目录，创建独立 Python 环境，安装依赖并运行全部后端测试后，原子切换 `current` 并重启服务；用健康接口的 `revision` 核对实际运行提交，失败则恢复旧 `current`、重启并复核健康。GitHub 再从正式 HTTPS 地址核对提交。保留旧版本和旧环境，不执行全局清理。没有数据库、持久用户文件或迁移步骤。

首次启用新版单元前，给旧发布目录加 `.venv` 软链接指向原共享环境，再安装 systemd 单元并 `daemon-reload`。手动回退时将 `current` 原子切回保留的旧版本、重启 `01-huoye.service`，随后复核 HTTPS 健康接口。若安装或测试阶段失败，尚未切换的候选目录留供排查；查明原因后由管理员处理，再重试。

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
