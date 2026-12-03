# Jellyfin 入库目录刷新

<img src="https://raw.githubusercontent.com/ok-bunny/MoviePilot-Plugins/main/icons/jellyfin-path-notify-v1.0.1.png" alt="Jellyfin 入库目录刷新插件图标" width="96" height="96">

如果新电影已经被 MoviePilot 整理到媒体库，而 Jellyfin 还没有显示，可以用这个插件通知 Jellyfin 检查入库位置。它也适用于电视剧新集和音乐专辑，尤其适合 MoviePilot 和 Jellyfin 分别部署、同一份文件在两边路径不同的情况。

## 从插件市场安装

1. 使用 **MoviePilot V3.2.18 或更高的 V3 版本**。打开插件市场的仓库设置，在现有列表中追加下面的地址并保存。使用环境变量配置市场时，对应的配置项是 `PLUGIN_MARKET`。

   ```text
   https://github.com/ok-bunny/MoviePilot-Plugins
   ```

2. 刷新插件市场，搜索 **Jellyfin 入库目录刷新**，点 **安装**。
3. 在 MoviePilot 的连接设置中确认 Jellyfin 媒体服务器已启用且连接测试通过。然后到 **已安装插件**，打开本插件的设置，在 **Jellyfin 连接** 中选择同名实例。插件复用这条连接的地址和 API Key，密钥只需保存在 MoviePilot 的连接设置里。

## 配置路径映射

打开插件设置里的 **媒体库路径映射**，每行按 `MoviePilot 整理目标根目录 => Jellyfin 媒体库根目录` 填写，两端都使用以 `/` 开头的 POSIX 绝对路径。示例包含电影、电视剧、音乐三个独立库。

```text
/media/library/Movies => /srv/media/Movies
/media/library/TV => /srv/media/TV
/media/library/Music => /srv/media/Music
```

左侧从 MoviePilot 目录设置中的**整理目标**取得。右侧在 **Jellyfin 控制台 → 媒体库** 中打开对应库，查看已添加的文件夹。如果 Jellyfin 运行在容器内，就填它的容器内路径；如果它直接运行在系统上，就填系统路径。两边看到同一路径时，两侧可以填一样的值。检查完成后，打开 **启用入库目录刷新** 并保存。

## 用一部新电影验证

1. 让 MoviePilot 成功整理一部新电影。按上述示例，假设整理后的文件是 `/media/library/Movies/示例电影 (2026)/示例电影 (2026).mkv`。
2. 打开插件日志，查找 **Jellyfin 已受理**。这次通知中的目录应为 `/srv/media/Movies/示例电影 (2026)`。也可以用一集新剧验证，位于 `Season 01` 的新集会通知对应的季目录。
3. 等待 Jellyfin 处理后，在对应媒体库搜索片名。**已受理**表示 Jellyfin 收到了通知，文件变更的等待时间、媒体识别和刮削还会影响作品何时显示。

## 刷新范围与排查

- **没有受理日志**时，先看 MoviePilot 整理历史是否成功，再核对成品路径是否落在映射左侧。插件处理成功整理的本地主媒体文件；失败、跳过覆盖、仅新增字幕或图片等情况都会略过。
- **有受理日志但搜不到**时，在 Jellyfin 已配置的库目录下核对文件是否存在、能否读取。同一次整理中相同的目录会合并；电影通常通知影片目录，剧集通知季目录，音乐通知专辑或碟片目录，直接位于库根的文件则只通知文件本身。
- **首次使用全新的空库**时，Jellyfin 可能还没有可供通知命中的父目录。放入第一部作品后若仍未出现，在 Jellyfin 中手动执行一次普通媒体库扫描。插件只调用 `POST /Library/Media/Updated`，不会发起全库扫描。
- Jellyfin 中已经可见的作品，会在 MoviePilot 执行 **同步媒体服务器** 任务后更新到 MoviePilot 的库存缓存。

## 运行测试

在仓库根目录运行以下命令。测试会在断网的临时 MoviePilot 容器中安装插件，使用模拟的 Jellyfin 服务检查路径通知。

```sh
docker run --rm --network none --tmpfs /config -w /app \
  -e MP_JELLYFIN_PATH_NOTIFY_HOST_TEST=1 \
  -e PLUGIN_LOCAL_REPO_PATHS=/fixture \
  -v "$PWD:/fixture:ro" \
  --entrypoint /opt/venv/bin/python \
  jxxghp/moviepilot-v3:3.2.18 \
  -B -m unittest discover -s /fixture/tests/v3/jellyfinpathnotify -v
```
