# qB 自定义分类

在 MoviePilot 新增下载时，按你写的规则给 qBittorrent 任务设置分类。分类名可以自己取，例如「演唱会现场」「给孩子看」或「原声带」。默认规则按电影、电视剧和音乐分为三类。

## 安装

1. 在 MoviePilot V3 的插件市场仓库列表中追加 `https://github.com/ok-bunny/MoviePilot-Plugins`。使用配置项时，对应 `PLUGIN_MARKET`。
2. 刷新插件市场，搜索「qB 自定义分类」并安装。
3. 打开插件设置，选择要处理的 qBittorrent 下载器，填写规则，启用并保存。
4. 如果已启用「下载任务分类与标签」插件，请在使用本插件前关闭旧插件的「自动设置分类」，避免两个插件同时给同一任务赋值。旧插件的站点标签等功能可以按需使用。

插件复用 MoviePilot 已连接的 qBittorrent 实例。支持版本从 MoviePilot **3.2.18** 起，已在 3.2.18 上验证。使用本地插件源时，可将 ZIP 解压，并把含 `package.v3.json` 的目录挂载到容器，加入 `PLUGIN_LOCAL_REPO_PATHS`。

[下载 v1.0.0 ZIP](https://github.com/ok-bunny/MoviePilot-Plugins/releases/download/v1.0.0/QBCategoryRules-1.0.0.zip)

## 写分类规则

一行一条，**从上到下，首次匹配即生效**。左边是要写入 qB 的分类名，右边是匹配条件。把具体规则放在前面，把电影、电视剧、音乐等通用规则放在最后。

```text
目标分类 | 媒体类型 | 媒体类别 | 站点 | 保存路径
```

上面一行是格式说明。下面的示例可以直接粘贴到插件的「分类规则」中：

```text
# 先处理特别分类
原声带 | 音乐 | * | * | /downloads/soundtracks*
剧场版 | 电影 | 动画电影
追番 | 电视剧 | 日番
纪录片精选 | 电视剧 | 纪录片
演唱会收藏 | * | * | * | /downloads/concerts*
# 把“示例站点”换成自己在 MoviePilot 中填写的站点名称
站点精选 | 电影 | * | 示例站点

# 其余新任务按媒体类型分类
音乐 | 音乐
电影 | 电影
电视剧 | 电视剧
```

| 条件 | 匹配值 |
| --- | --- |
| 媒体类型 | MoviePilot 识别出的类型，如 `电影`、`电视剧`、`音乐`。 |
| 媒体类别 | MoviePilot 自动分类策略的类别全路径或末级名称，如 `动画电影`、`日番` 或 `Album`。 |
| 站点 | 下载事件里记录的 MoviePilot 站点名称。 |
| 保存路径 | 任务在 qBittorrent 中实际显示的保存目录，如 `/downloads/concerts`。使用自己的下载器路径。 |

同一行填写的条件要同时满足。空条件与省略的末尾条件等同于 `*`。`*` 匹配任意数量的字符，`?` 匹配单个字符，英文字母匹配时忽略大小写。空行及以 `#` 开头的行会被跳过。没有匹配规则的任务会保留当前分类。

## 新任务的处理范围

- 默认只给分类为空的新任务赋值。勾选「允许替换已有分类」后，可以按规则更换新任务已有的分类。
- 目标分类缺失时，插件会尝试在 qBittorrent 中创建。插件只处理所选下载器中新建任务的下载事件，已有做种任务不会被批量重分类。
- 为保护保存路径，插件会跳过开启自动种子管理的任务。qBittorrent 的「手动模式下使用分类路径」需要关闭；无法确认管理状态时，插件也会跳过写入。规则只设置任务分类，下载目录继续由 MoviePilot 的目录配置决定。

## 测试

在仓库根目录运行以下命令，可在断网的临时 MoviePilot 容器内运行规则测试和宿主集成测试。测试会创建临时配置，并用模拟的 qBittorrent 接收分类操作。

```sh
docker run --rm --network none --tmpfs /config -w /app \
  -e MP_QB_RULES_HOST_TEST=1 \
  -v "$PWD/plugins.v3/qbcategoryrules:/app/app/plugins/qbcategoryrules:ro" \
  -v "$PWD/tests/v3/qbcategoryrules:/qa:ro" \
  --entrypoint /opt/venv/bin/python \
  jxxghp/moviepilot-v3:3.2.18 -m unittest discover -s /qa -v
```

本插件采用 GPL-3.0 许可证。它是独立的 MoviePilot V3 插件，可以与原插件分别安装和管理。[许可证](LICENSE) · [MoviePilot 官方插件开发指南](https://github.com/jxxghp/MoviePilot-Plugins/blob/main/docs/Plugin_Development.md)
