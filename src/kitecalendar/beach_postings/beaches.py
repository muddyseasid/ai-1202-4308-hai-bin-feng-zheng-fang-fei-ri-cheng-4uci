from .postings import searchable, UNIT
from ..primitives import Problem


class BeachDirectory:
    """海滩名册：把查询里的编码、中文名或其前缀解析成唯一的海滩键。

    名册只由当前版目录派生，不随查询变化。前缀命中多于一个海滩时返回 None，
    由调用方决定放弃定向（保持全局检索）或报错，避免把单字猜测强加到错滩。
    """

    def __init__(self, entries):
        # entries: {beach_key: frozenset(可匹配的归一化词面，含编码本身)}
        self.entries = dict(entries)
        self.by_surface = {}
        for beach, surfaces in entries.items():
            for surface in surfaces:
                self.by_surface.setdefault(surface, set()).add(beach)

    @classmethod
    def from_rows(cls, rows):
        grouped = {}
        for row in rows:
            beach = row['fields']['beach']
            surfaces = grouped.setdefault(beach, set())
            surfaces.add(searchable(beach))
            # 标签里的中文滩名（如「北沙滩亲子场」）整体入册，并保留 UNIT 切出的短名。
            for token in UNIT.findall(searchable(row['label'])):
                surfaces.add(token)
        return cls({beach: frozenset(surfaces) for beach, surfaces in grouped.items()})

    @classmethod
    def from_registry(cls, entries):
        return cls(dict(entries))

    def resolve(self, raw):
        surface = searchable(raw)
        if not surface:
            return None
        exact = self.by_surface.get(surface)
        if exact is not None:
            return next(iter(exact)) if len(exact) == 1 else None
        # 只接受精确命中或前缀命中；任意子串会让出现在滩名里的活动词（如「风筝」）
        # 反向劫持选滩，故不纳入。多滩同前缀时视为歧义，返回 None 由调用方放弃定向。
        matches = {beach for beach, surfaces in self.entries.items()
                   if any(name.startswith(surface) for name in surfaces)}
        return next(iter(matches)) if len(matches) == 1 else None

    def mention(self, query_tokens):
        for token in query_tokens:
            beach = self.resolve(token)
            if beach is not None:
                return beach, token
        return None, None


def resolve_scope(frame, directory):
    """合并请求显式 `beach` 与问题文本里的滩名，两者冲突时拒绝。

    返回 (滩键, 需要从检索词中剔除的滩名词面)。
    """
    explicit = frame.beach
    if explicit is not None:
        selected = directory.resolve(explicit)
        if selected is None:
            raise Problem('UNKNOWN_BEACH', 'beach', 404)
        return selected, searchable(explicit)
    beach, surface = directory.mention(frame.tokens)
    return beach, surface
