# 1.3.0 三服公开曲库维护

主站使用 `maigen-catalog-v2.timer`，每周四北京时间 03:30 触发一次。服务器在计划时间离线时由 systemd 补跑。单次失败每隔 15 分钟重试，6 小时内最多启动 3 次。

程序安装在 `/opt/maigen-catalog-v2/`，服务用户是已有的 `mbvgen-updater`。程序使用已有的 `/etc/mbvgen/secrets/catalog/metadata.conf` 和 rclone remote `catalog-metadata:nickbit-maigen-images/metadata_json/v2`。凭据只从服务器上的该配置读取。部署需要 Python 3.10+（含 zoneinfo 和时区数据）、FFmpeg、rclone 和 systemd。

## 更新和检查

从此目录安装或更新，保留已有状态目录与 OSS 对象。

```sh
sudo install -d -m 755 /opt/maigen-catalog-v2
sudo install -m 644 catalog.py publish.py /opt/maigen-catalog-v2/
sudo install -m 644 maigen-catalog-v2.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now maigen-catalog-v2.timer
sudo systemctl start maigen-catalog-v2.service
systemctl list-timers --all maigen-catalog-v2.timer
systemctl show maigen-catalog-v2.service -p Result -p ExecMainStatus
journalctl -u maigen-catalog-v2.service --since '8 days ago'
```

## 发布内容

公开根目录为 `https://nickbit-maigen-images.oss-cn-shanghai.aliyuncs.com/metadata_json/v2`。版本目录包含 `releases/<revision>/maimai.json` 和 `releases/<revision>/chunithm.json`。两份文件均成功匿名读取、解析并与构建结果比较后，生产器更新 `active.json`。曲绘位于 `jackets/<游戏>/<图片标识>.png`，对来源图实际解码并重新编码。获取失败的来源会尝试该歌曲的其他图片地址，镜像失败的图片会在下次运行重试。

本机 `/var/lib/maigen-catalog-v2/` 保留成功发布版本、镜像批次回执和运行锁。上游错误、版本落后、曲库明显缩小、写入失败等情况会使任务失败，已发布版本仍可使用。历史版本目录没有自动删除操作。需要重试时可执行 `sudo systemctl restart maigen-catalog-v2.service`。已完成的曲绘批次会复用。

在本机构建可使用 `python3 publish.py --state /已有可写测试目录 --build-only`（Linux）；此模式下载源数据并生成本地版本，不向 OSS 写入。运行 `python3 test_catalog.py` 可检查关键区服匹配和版本边界。
