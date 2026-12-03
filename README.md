# MoviePilot V3 插件

| 插件 | 适用场景 | 教程 |
| --- | --- | --- |
| <img src="icons/qb-category-rules-v1.0.1.png" width="48" height="48" alt=""> **qB 自定义分类** | MoviePilot 向 qBittorrent 新增下载时，根据媒体类型、媒体类别、来源站点或保存路径填写任务分类。 | [快速配置、目录规则和排查](plugins.v3/qbcategoryrules/README.md) |
| <img src="icons/jellyfin-path-notify-v1.0.1.png" width="48" height="48" alt=""> **Jellyfin 入库目录刷新** | MoviePilot 整理完成后，把新影片、季或专辑所在的位置发送给 Jellyfin，方便它发现新媒体。 | [路径映射、局部刷新与验证](plugins.v3/jellyfinpathnotify/README.md) |

## 从插件市场安装

1. 在 MoviePilot V3 的插件页打开**插件市场设置**。在现有仓库地址末尾追加下面的地址，多个仓库用英文逗号分隔。
2. 保存并刷新市场，搜索 **qB 自定义分类** 或 **Jellyfin 入库目录刷新**，选择需要的插件安装。
3. 在已安装插件中打开设置，选择自己的下载器或媒体服务器，按对应教程填写规则或路径，启用并保存。

```text
https://github.com/ok-bunny/MoviePilot-Plugins
```

两个插件各自独立，可单独安装和启用。最低声明版本为 MoviePilot **3.2.18**。本版本已在 MoviePilot 3.2.18 的隔离环境测试。

## ZIP 与本地插件源

[下载 v1.0.1 插件包](https://github.com/ok-bunny/MoviePilot-Plugins/releases/download/v1.0.1/MoviePilot-Plugins-1.0.1.zip)。解压后，把含有 `package.v3.json` 的目录作为 MoviePilot 的本地插件源。Docker 部署需将该目录挂载到容器，并把容器内的路径加入 `PLUGIN_LOCAL_REPO_PATHS`。

[GPL-3.0 许可证](LICENSE) · [MoviePilot 官方插件开发指南](https://github.com/jxxghp/MoviePilot-Plugins/blob/main/docs/Plugin_Development.md)
