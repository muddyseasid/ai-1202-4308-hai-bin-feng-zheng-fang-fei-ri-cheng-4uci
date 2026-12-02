from .postings import UNIT, searchable
from ..primitives import decode, stable


TABLE = 'beach_directory'


def ensure(connection):
    # 延迟建表，避免为新增能力提升 schema 版本而使既有台账无法打开。
    connection.execute(
        f'''CREATE TABLE IF NOT EXISTS {TABLE} (
            beach TEXT PRIMARY KEY,
            surfaces TEXT NOT NULL,
            updated_at INTEGER NOT NULL
        )''')


def surfaces_for(rows):
    """按滩聚合可匹配词面（编码本身 + 标签里的中文短名）。

    rows 是版目录 {key: row}；撤场墓碑没有 fields，按滩聚合时跳过。
    """
    grouped = {}
    for row in rows.values():
        if row.get('withdraw'):
            continue
        beach = row['fields']['beach']
        grouped.setdefault(beach, []).append(row)
    return grouped


def refresh(connection, affected, rows, at):
    """只重建受影响海滩的名册条目，其他滩保持不变；历史滩名不删除。"""
    ensure(connection)
    grouped = surfaces_for(rows)
    for beach in sorted(affected):
        current = connection.execute(
            f'SELECT surfaces FROM {TABLE} WHERE beach=?', (beach,)).fetchone()
        known = set(decode(current['surfaces'])) if current is not None else set()
        for row in grouped.get(beach, ()):
            known.add(row['fields']['beach'].casefold())
            known.update(UNIT.findall(searchable(row['label'])))
        connection.execute(
            f'''INSERT INTO {TABLE}(beach,surfaces,updated_at) VALUES(?,?,?)
                ON CONFLICT(beach) DO UPDATE SET surfaces=excluded.surfaces,
                    updated_at=excluded.updated_at''',
            (beach, stable(sorted(known)), at))


def load(connection):
    ensure(connection)
    stored = connection.execute(f'SELECT beach,surfaces FROM {TABLE}')
    return {row['beach']: frozenset(decode(row['surfaces'])) for row in stored}
