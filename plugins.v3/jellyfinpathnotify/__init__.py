"""MoviePilot V3 整理完成后向 Jellyfin 提交局部路径变更。"""

from app.sdk.events import Event, eventmanager
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase
from app.sdk.services import MediaServerHelper
from app.schemas.types import EventType

from .jellyfin_client import JellyfinNotifyError, notify_paths
from .paths import parse_mappings, target_directories


class JellyfinPathNotify(_PluginBase):
    """只通知整理成品所在的位置，交由 Jellyfin 合并同一路径的连续变更。"""

    plugin_name = "Jellyfin 入库目录刷新"
    plugin_desc = "电影、剧集和音乐整理成功后，通知 Jellyfin 检查入库目录。"
    plugin_icon = "https://raw.githubusercontent.com/ok-bunny/MoviePilot-Plugins/main/icons/jellyfin-path-notify-v1.0.1.png"
    plugin_readme = "https://github.com/ok-bunny/MoviePilot-Plugins/blob/main/plugins.v3/jellyfinpathnotify/README.md"
    plugin_version = "1.0.1"
    plugin_author = "ok-bunny"
    plugin_config_prefix = "jellyfinpathnotify_"
    plugin_order = 20
    auth_level = 1

    def init_plugin(self, config=None):
        config = config or {}
        server = config.get("server")
        self._error = ""
        target = None
        try:
            roots = parse_mappings(config.get("mappings", ""))
            if config.get("enabled") is True:
                if not isinstance(server, str) or not server.strip() or not roots:
                    raise ValueError("请选择 Jellyfin 实例，并填写至少一条媒体库路径映射")
                target = (server, roots)
        except ValueError as exc:
            self._error = str(exc)
            logger.warning(f"Jellyfin 入库目录刷新配置无效：{self._error}")
        self._target = target

    def get_state(self):
        return self._target is not None

    @eventmanager.register(EventType.TransferComplete)
    def transfer_complete(self, event: Event):
        """主媒体成功入库才发送，网络异常不会改变文件的整理结果。"""
        target = self._target
        if target is None or not event:
            return
        server, roots = target
        paths = target_directories(event.event_data, roots)
        if not paths:
            return
        try:
            conf = MediaServerHelper().get_config(server)
            if not conf or not conf.enabled or conf.type != "jellyfin":
                logger.warning("入库目录通知已跳过：所选 Jellyfin 连接已停用或不存在")
                return
            connection = conf.config or {}
            notify_paths(connection.get("host"), connection.get("apikey"), paths)
        except (ValueError, JellyfinNotifyError) as exc:
            logger.warning(f"Jellyfin 入库目录通知失败：{exc}")
            return
        except Exception as exc:
            logger.warning(f"读取 Jellyfin 连接或提交目录通知失败（{type(exc).__name__}）")
            return
        logger.info(f"Jellyfin 已受理 {len(paths)} 个入库位置：{'、'.join(paths)}")

    def get_form(self):
        configs = MediaServerHelper().get_configs()
        names = sorted(name for name, conf in configs.items() if conf.type == "jellyfin")
        fields = [
            {"component": "VSwitch", "props": {"model": "enabled", "label": "启用入库目录刷新"}},
            {"component": "VSelect", "props": {
                "model": "server", "label": "Jellyfin 连接", "items": names,
            }},
            {"component": "VTextarea", "props": {
                "model": "mappings", "label": "媒体库路径映射", "rows": 4, "auto-grow": True,
                "placeholder": "/media/library/Movies => /srv/media/Movies",
                "hint": "每个媒体库一行：MoviePilot 整理目标根目录 => Jellyfin 看到的库根目录。两端均使用绝对路径。",
                "persistent-hint": True, "error-messages": [self._error] if self._error else [],
            }},
        ]
        return [{"component": "VForm", "content": fields}], {
            "enabled": False, "server": "", "mappings": "",
        }

    def get_api(self):
        return []

    def get_page(self):
        return []

    def stop_service(self):
        self._target = None
