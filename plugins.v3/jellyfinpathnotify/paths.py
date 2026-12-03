"""从 MoviePilot 整理回执提取 Jellyfin 需要重新检查的本地路径。"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePosixPath


PathMappings = tuple[tuple[PurePosixPath, PurePosixPath], ...]

# 对照 MoviePilot 3.2.18 的 RMT_MEDIAEXT、RMT_AUDIOEXT，并涵盖几种常见自定义格式。
# 批量回执的 file_list_new 也可能包含字幕、图片、歌词和其他附属文件。
_MEDIA_SUFFIXES = frozenset("""
    .mp4 .mkv .ts .iso .rmvb .avi .mov .mpeg .mpg .wmv .3gp .asf .m4v .flv
    .m2ts .strm .tp .f4v .webm .mts .vob .m2v
    .aac .ac3 .amr .caf .cda .dsf .dff .kar .m4a .mp1 .mp2 .mp3 .mid .mod
    .mka .mpc .nsf .ogg .pcm .rmi .s3m .snd .spx .tak .tta .vqf .wav .wma
    .aifc .aiff .alac .adif .adts .ape .flac .midi .opus .sfalc .aif .oga
""".split())


def _absolute_path(raw: object) -> PurePosixPath | None:
    if not isinstance(raw, str) or not raw.startswith("/") or "//" in raw or "\\" in raw:
        return None
    if any(ord(c) < 32 or ord(c) == 127 for c in raw):
        return None
    # PurePosixPath 会吞掉 "."，所以先检查原始分段。
    if any(part in (".", "..") for part in raw.split("/")):
        return None
    path = PurePosixPath(raw)
    return path if path.parent != path else None


def parse_mappings(text: str) -> PathMappings:
    """每行一条「MoviePilot 库根 => Jellyfin 库根」，按最具体的源路径优先。"""
    if not isinstance(text, str):
        raise ValueError("媒体库路径映射必须是文本")
    mappings = {}
    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split("=>")
        if len(fields) != 2:
            raise ValueError(f"第 {number} 行应使用一个 => 分隔两个库根")
        source, destination = (_absolute_path(field.strip()) for field in fields)
        if source is None or destination is None:
            raise ValueError(f"第 {number} 行需要绝对库路径，不能使用 /、点路径或反斜杠")
        if source in mappings and mappings[source] != destination:
            raise ValueError(f"第 {number} 行为同一 MoviePilot 库根指定了不同目标")
        mappings[source] = destination
    return tuple(sorted(mappings.items(), key=lambda pair: len(pair[0].parts), reverse=True))


def _field(obj: object, name: str):
    return obj.get(name) if isinstance(obj, Mapping) else getattr(obj, name, None)


def _media_files(result: object):
    target = _field(result, "target_item")
    directory = _field(result, "target_diritem")
    # file_list_new 只有路径字符串，存储身份要从目标项确认，不能借用源文件的存储。
    storages = [_field(item, "storage") for item in (target, directory) if item is not None]
    if "local" not in storages or any(storage not in (None, "local") for storage in storages):
        return
    paths = _field(result, "file_list_new")
    if isinstance(paths, (list, tuple)):
        yield from paths
    if _field(target, "type") == "file":
        yield _field(target, "path")


def target_directories(event_data: object, mappings: PathMappings) -> tuple[str, ...]:
    """成功回执中的媒体文件按叶子目录去重。直接落在库根时仅返回文件。"""
    result = _field(event_data, "transferinfo")
    if not mappings or _field(result, "success") is not True or _field(result, "overwrite_skipped"):
        return ()
    notifications = {}
    library_roots = {destination for _, destination in mappings}
    for raw in _media_files(result):
        path = _absolute_path(raw)
        if path is None or raw.endswith("/") or path.suffix.lower() not in _MEDIA_SUFFIXES:
            continue
        for source, destination in mappings:
            if not path.is_relative_to(source):
                continue
            if path != source:
                target = destination / path.relative_to(source)
                parent = target.parent
                # 不能通知库根，也不能通知另一条映射的库根的上级目录。
                notify = target if any(root.is_relative_to(parent) for root in library_roots) else parent
                notifications[notify.as_posix()] = None
            break
    return tuple(notifications)
