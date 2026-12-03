"""为 MoviePilot 新增的 qBittorrent 任务按规则设置分类。"""

from collections.abc import Mapping, Sequence
from fnmatch import fnmatchcase
import re
from threading import Lock
from time import sleep
from typing import NamedTuple
from unicodedata import normalize

from app.sdk.events import Event, eventmanager
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase
from app.sdk.services import DownloaderHelper
from app.schemas.types import EventType


DEFAULT_RULES = "音乐 | 音乐\n电影 | 电影\n电视剧 | 电视剧"
_HASH = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")
_MEDIA_TYPES = {"movie": "电影", "tv": "电视剧", "music": "音乐", "unknown": "未知"}


class Rule(NamedTuple):
    category: str
    patterns: tuple[str, ...]

    def matches(self, fields):
        return all(
            any(fnmatchcase(normalize("NFC", value).casefold(), pattern) for value in choices)
            for pattern, choices in zip(self.patterns, fields)
        )


def parse_rules(text):
    """编译整份配置。任一有效行格式有误时拒绝整份规则。"""
    if not isinstance(text, str) or len(text) > 65536:
        raise ValueError("规则文本无效或超过 65536 个字符")
    rules = []
    for number, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        values = [part.strip() for part in line.split("|")]
        target, conditions = values[0], values[1:]
        if (not target or len(target) > 128 or not target.isprintable() or "\\" in target
                or any(not part.strip() or part.strip() in (".", "..") for part in target.split("/"))):
            raise ValueError(f"第 {number} 行的目标分类名称无效")
        if len(conditions) > 4 or any(len(p) > 512 or not p.isprintable() for p in conditions if p):
            raise ValueError(f"第 {number} 行的匹配条件无效")
        # 仅 * 和 ? 是通配符，文件夹或站点名称中的方括号按字面匹配。
        patterns = [
            normalize("NFC", pattern or "*").casefold().replace("[", "[[]")
            for pattern in conditions
        ]
        patterns.extend(["*"] * (4 - len(patterns)))
        rules.append(Rule(target, tuple(patterns)))
    return tuple(rules)


def _field(obj, name):
    return obj.get(name) if isinstance(obj, Mapping) else getattr(obj, name, None)


def _category_names(media):
    effective = _field(_field(media, "classification"), "effective")
    path = _field(effective, "category_path")
    names = []
    if path and isinstance(path, (list, tuple)) and all(isinstance(v, str) for v in path):
        names.append("/".join(path))
    elif isinstance(path, str):
        names.append(path)
    for key in ("library_category", "category"):
        name = _field(media, key)
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return tuple(dict.fromkeys(names + [v.rsplit("/", 1)[-1] for v in names])) or ("",)


def _manual_torrent(client, torrent_hash, *, retry_missing=False):
    rows = client.torrents_info(torrent_hashes=torrent_hash)
    if retry_missing and isinstance(rows, Sequence) and not isinstance(rows, (str, bytes)) and not rows:
        # 新增事件有时比 qB 的查询列表先到。只重试空列表，不重试鉴权或安全检查。
        sleep(0.25)
        rows = client.torrents_info(torrent_hashes=torrent_hash)
    if not rows or len(rows) != 1:
        return None
    row = rows[0]
    identity = _field(row, "hash")
    if not isinstance(identity, str) or identity.casefold() != torrent_hash.casefold():
        return None
    if _field(row, "auto_tmm") is not False:
        return None
    category, path = _field(row, "category"), _field(row, "save_path")
    if not isinstance(category, str) or not isinstance(path, str) or not path:
        return None
    return category, path


class QBCategoryRules(_PluginBase):
    plugin_name = "qB 自定义分类"
    plugin_desc = "按媒体类型、媒体类别、站点和保存路径，为新下载的 qBittorrent 任务设置分类。"
    plugin_icon = "https://raw.githubusercontent.com/ok-bunny/MoviePilot-Plugins/main/icons/qb-category-rules-v1.0.1.png"
    plugin_readme = "https://github.com/ok-bunny/MoviePilot-Plugins/blob/main/plugins.v3/qbcategoryrules/README.md"
    plugin_version = "1.0.1"
    plugin_author = "ok-bunny"
    author_url = "https://github.com/ok-bunny"
    plugin_config_prefix = "qbcategoryrules_"
    plugin_order = 10
    auth_level = 1
    _enabled = False
    _rule_error = None

    def init_plugin(self, config=None):
        config = config if isinstance(config, Mapping) else {}
        self._enabled = config.get("enabled") is True
        self._replace = config.get("replace_existing") is True
        names = config.get("downloaders", [])
        self._downloaders = {v for v in names if isinstance(v, str) and v} if isinstance(names, list) else set()
        self._write_lock = Lock()
        self._rule_error = None
        try:
            self._rules = parse_rules(config.get("rules", DEFAULT_RULES))
        except ValueError as error:
            self._rules = ()
            self._rule_error = str(error)
            logger.warning(f"qB 自定义分类配置无效，已跳过分类。{error}")

    def get_state(self):
        return self._enabled and bool(self._rules) and bool(self._downloaders)

    @eventmanager.register(EventType.DownloadAdded)
    def download_added(self, event: Event):
        if not self.get_state():
            return
        data = _field(event, "event_data")
        action = _field(data, "task_action")
        if getattr(action, "value", action) not in (None, "", "created"):
            return
        name = _field(data, "downloader")
        torrent_hash = _field(data, "hash")
        context = _field(data, "context")
        if not isinstance(name, str) or name not in self._downloaders or context is None:
            return
        if not isinstance(torrent_hash, str) or not _HASH.fullmatch(torrent_hash):
            return
        media = _field(context, "media_info")
        media_type = _field(media, "type")
        media_type = getattr(media_type, "value", media_type)
        media_type = media_type.strip() if isinstance(media_type, str) else ""
        media_type = _MEDIA_TYPES.get(media_type.casefold(), media_type or "未知")
        site = _field(_field(context, "torrent_info"), "site_name")
        fields = ((media_type,), _category_names(media), (site if isinstance(site, str) else "",))
        try:
            service = DownloaderHelper().get_service(name=name, type_filter="qbittorrent")
            if not service or service.type != "qbittorrent" or not service.instance:
                return
            with self._write_lock:
                self._apply(service.instance.qbc, torrent_hash, fields)
        except Exception as error:
            # qB 错误信息可能包含请求地址或原始请求。只记录错误类型。
            logger.warning(f"qB 自定义分类未完成，请检查下载器连接和权限（{type(error).__name__}）")

    def _apply(self, client, torrent_hash, fields):
        snapshot = _manual_torrent(client, torrent_hash, retry_missing=True)
        if snapshot is None:
            return
        previous, save_path = snapshot
        if previous and not self._replace:
            return
        fields = (*fields, (save_path,))
        target = next((rule.category for rule in self._rules if rule.matches(fields)), None)
        if not target or target == previous:
            return
        if _field(client.app_preferences(), "use_category_paths_in_manual_mode") is not False:
            return
        categories = client.torrents_categories()
        if not isinstance(categories, Mapping):
            return
        if target not in categories:
            try:
                client.torrents_create_category(name=target)
            except Exception:
                # 并发创建和响应丢失都可能报错，以实际分类列表为准。
                pass
            refreshed = client.torrents_categories()
            if not isinstance(refreshed, Mapping) or target not in refreshed:
                logger.warning("qB 自定义分类无法确认目标分类已创建，已跳过任务")
                return
        # 读取配置或创建分类期间，用户可能改过任务的分类、保存路径或管理方式。
        if _manual_torrent(client, torrent_hash) != snapshot:
            return
        if _field(client.app_preferences(), "use_category_paths_in_manual_mode") is not False:
            return
        client.torrents_set_category(category=target, torrent_hashes=torrent_hash)

    def get_form(self):
        try:
            configs = DownloaderHelper().get_configs(include_disabled=True)
            names = sorted(name for name, config in configs.items() if _field(config, "type") == "qbittorrent")
        except Exception:
            names = []
        form = [
            {"component": "VSwitch", "props": {"model": "enabled", "label": "启用插件"}},
            {"component": "VSelect", "props": {
                "model": "downloaders", "label": "qBittorrent 下载器", "items": names,
                "multiple": True, "chips": True,
                "hint": "选择要处理的实例。仅处理 MoviePilot 发出的新增下载事件。", "persistent-hint": True,
            }},
            {"component": "VTextarea", "props": {
                "model": "rules", "label": "分类规则", "rows": 6, "auto-grow": True,
                "error-messages": [self._rule_error] if self._rule_error else [],
                "placeholder": "动画 | 电影 | 动画电影\n音乐 | 音乐",
                "hint": "每行按「目标分类 | 媒体类型 | 媒体类别 | 站点 | 保存路径」填写。首条匹配生效。"
                        "* 匹配任意字符，? 匹配单个字符。空条件或省略的末尾条件匹配所有值，# 开头的行为注释。"
                        "媒体类别可填完整分类路径或末级名称，保存路径使用下载器中的路径。",
                "persistent-hint": True,
            }},
            {"component": "VSwitch", "props": {
                "model": "replace_existing", "label": "允许替换已有分类",
                "hint": "默认只填空分类。自动管理的任务、启用了手动模式分类路径的下载器都会跳过。",
                "persistent-hint": True,
            }},
        ]
        return [{"component": "VForm", "content": form}], {
            "enabled": False, "downloaders": [], "rules": DEFAULT_RULES, "replace_existing": False,
        }

    def get_api(self):
        return []

    def get_page(self):
        return []

    def stop_service(self):
        pass
