from functools import lru_cache
from .beaches import BeachDirectory, resolve_scope
from .contracts import Hit, Retrieval, visible_listing
from .postings import Postings, domain_lane, rank_fuse
from . import registry
from ..primitives import Problem, decode, stable


@lru_cache(maxsize=128)
def scoped_index(serialized, scope):
    # 键含本滩序列化子集：其他海滩增删目录不会改变本滩键，索引对象直接复用；
    # 本滩发布或撤场改变子集后键随之变化，下一次查询构建新索引（read-after-write）。
    # 版号安全由 retrieve 入口的 edition/stamp 校验保证，缓存只按内容寻址。
    return Postings(decode(serialized))


@lru_cache(maxsize=8)
def directory_index(payload):
    return BeachDirectory.from_registry(decode(payload))


def retrieve(intent, edition, frame, live, connection=None):
    labels = (edition.number, edition.stamp)
    if labels != (intent.edition,intent.stamp) or live.edition != labels[0]:
        raise Problem('RETRIEVAL_VERSION_CHANGED',status=409)
    # 名册基于当前存活的完整行（含对当前身份不可见的），不纳入只有 key/revision 的撤场墓碑；
    # 整滩撤场后由持久化名册保留滩名，定向请求识别该滩并返回空。
    live_rows = tuple(row for _,row in sorted(edition.rows.items()) if not row.get('withdraw'))
    registered = registry.load(connection) if connection is not None else {}
    directory = (directory_index(stable({beach: sorted(surfaces) for beach, surfaces in registered.items()}))
                 if registered else BeachDirectory.from_rows(live_rows))
    visible = tuple(row for row in live_rows
                    if visible_listing(row,frame.actor,frame.at,live.states.get(row['key'])))
    beach, mention_surface = resolve_scope(frame, directory)
    if beach is not None:
        visible = tuple(row for row in visible if row['fields']['beach'] == beach)
    route_labels = ('lexical','prefix','domain')
    indexed = scoped_index(stable(visible),beach or '*') if visible else None
    # 文本里的滩名只承担定向作用，不应再作为检索词参与本滩排序。
    terms = tuple(term for term in intent.positive if not _is_mention(term, mention_surface))
    if not visible or not intent.positive:
        return Retrieval(*labels,(),len(visible),dict.fromkeys(route_labels,0),beach)
    eligible = indexed.eligible(intent.excluded)
    if not terms:
        # 只给滩名（或被负向词清空）时：本滩全部合规卡走 domain 路兜底，仍能出具场次。
        palette = domain_lane(indexed,intent,set(eligible))
        scores = rank_fuse({'lexical':{},'prefix':{},'domain':palette},max(16,frame.size*4))
        counts = {'lexical':0,'prefix':0,'domain':len(palette)}
    else:
        broad = indexed.lexical(terms,eligible)
        exact = indexed.secondary(terms,eligible)
        palette = domain_lane(indexed,intent,set(broad).union(exact))
        counts = {name:len(values) for name,values in zip(route_labels,(broad,exact,palette),strict=True)}
        scores = rank_fuse(dict(zip(route_labels,(broad,exact,palette),strict=True)),max(16,frame.size*4))
    ledger = []
    for ref in sorted(scores,key=lambda ref:(-scores[ref][0],ref)):
        rating,evidence = scores[ref]
        entity = indexed.documents[ref]
        ledger.append(Hit(entity,rating,evidence,indexed.matched(ref,terms),labels[0]))
    return Retrieval(*labels,tuple(ledger),len(visible),counts,beach)


def _is_mention(term, surface):
    if not surface:
        return False
    needle = surface.casefold()
    word = term.casefold()
    return word == needle or needle in word or word in needle
