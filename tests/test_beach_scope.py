from kitecalendar.beach_postings.beaches import BeachDirectory
from kitecalendar.beach_postings.postings import Postings, rank_fuse
from kitecalendar.beach_postings.service import retrieve, scoped_index, directory_index
from kitecalendar.field_closures.contracts import LiveView
from kitecalendar.flyer_request.service import prepare
from kitecalendar.primitives import RequestFrame
from kitecalendar.weather_releases.service import head
from tests import Workspace


def card(key_id, beach, label, body, tags, *, revision=2, group=None, audience=('reader', 'reviewer')):
    return {
        'key': key_id, 'revision': revision, 'label': label, 'body': body,
        'market': 'shore', 'group': group or beach,
        'opens': 1796173200, 'closes': 1796205600,
        'audience': list(audience), 'tags': list(tags),
        'fields': {'beach': beach, 'gust_kmh': 18.0, 'cross_kmh': 6.0,
                   'length_m': 30, 'family': True, 'announced': 1796176700,
                   'wind_code': 'NW'},
    }


class TestBeachScope(Workspace):
    def setUp(self):
        super().setUp()
        self._seq = 0
        scoped_index.cache_clear()
        directory_index.cache_clear()

    def build_catalog(self, rows, batch='beach-shipment'):
        self.desk.stage({'batch': batch, 'rows': list(rows)})
        return self.desk.release({'batch': batch, 'expected': 0,
                                  'aliases': self.case['aliases'], 'at': self.at})

    def search(self, *, query=None, beach=None):
        self._seq += 1
        message = {**self.case['normal'], 'request': f'scope-{self._seq}', 'at': self.at}
        if query is not None:
            message['query'] = query
        if beach is not None:
            message['beach'] = beach
        with self.desk.store.transaction() as tx:
            catalog = head(tx)
            frame = RequestFrame.read(message, self.reader)
            terms = prepare(frame, catalog)
            return retrieve(terms, catalog, frame, LiveView(catalog.number, 0, {}), tx)

    def test_directory_resolves_codes_names_and_single_char_prefix(self):
        directory = BeachDirectory.from_rows((
            card('a1', 'north', '北沙滩亲子场', '北滩', []),
            card('b1', 'outer', '外堤软翼场', '外堤', []),
            card('c1', 'north-bay', '北湾训练场', '北湾', []),
        ))
        self.assertEqual(directory.resolve('north'), 'north')
        self.assertEqual(directory.resolve('NORTH'), 'north')
        self.assertEqual(directory.resolve('北沙滩'), 'north')
        # 单字/短名走前缀：「北」同时是北沙滩与北湾的前缀，视为歧义不强行定向。
        self.assertIsNone(directory.resolve('北'))
        self.assertEqual(directory.resolve('北沙'), 'north')
        self.assertEqual(directory.resolve('北湾'), 'north-bay')
        self.assertEqual(directory.resolve('外'), 'outer')
        self.assertIsNone(directory.resolve('不存在的滩'))

    def test_activity_word_inside_a_label_cannot_hijack_beach_scope(self):
        # 「风筝」是活动词，只是恰好出现在滩名标签里；不能用子串匹配把它当成某个滩。
        directory = BeachDirectory.from_rows((
            card('o1', 'outer', '外堤风筝场', '风筝冲浪训练场地。', ['风筝']),
            card('o2', 'outer', '外堤夜光场', '夜光风筝。', ['风筝', '夜光']),
            card('n1', 'north', '北沙滩亲子场', '海岸风筝。', ['风筝']),
        ))
        self.assertIsNone(directory.resolve('风筝'))
        self.assertIsNone(directory.resolve('夜光'))
        # 真正的滩名前缀仍然有效。
        self.assertEqual(directory.resolve('外堤'), 'outer')
        self.assertEqual(directory.resolve('北沙'), 'north')

    def test_scoped_retrieval_only_returns_the_selected_beach(self):
        rows = (
            card('north-1', 'north', '北沙滩亲子场', '海岸风筝北滩开放亲子体验。', ['海岸', '风筝']),
            card('north-2', 'north', '北沙滩夜光场', '夜光风筝北滩夜场。', ['风筝', '夜光']),
            card('outer-1', 'outer', '外堤软翼场', '外堤海岸风筝软翼场相对顺风。', ['海岸', '风筝']),
            card('outer-2', 'outer', '外堤夜光场', '外堤夜光风筝夜场。', ['风筝', '夜光']),
        )
        self.build_catalog(rows)
        scoped = self.search(query='查 风筝', beach='north')
        self.assertEqual({hit.row['fields']['beach'] for hit in scoped.hits}, {'north'})
        self.assertEqual({hit.row['key'] for hit in scoped.hits}, {'north-1', 'north-2'})
        # 回执口径只计本滩：池大小不包含外堤，结果对象也带上定向滩。
        self.assertEqual(scoped.pool_size, 2)
        self.assertEqual(scoped.beach, 'north')

    def test_short_beach_name_prefix_finds_compliant_listings(self):
        rows = (
            card('north-1', 'north', '北沙滩亲子场', '海岸风筝北滩开放亲子体验。', ['海岸', '风筝']),
            card('outer-1', 'outer', '外堤软翼场', '外堤海岸风筝软翼场。', ['海岸', '风筝']),
        )
        self.build_catalog(rows)
        via_field = self.search(query='查 风筝', beach='北沙')
        self.assertEqual({hit.row['key'] for hit in via_field.hits}, {'north-1'})
        via_text = self.search(query='北沙 风筝')
        self.assertEqual({hit.row['key'] for hit in via_text.hits}, {'north-1'})
        self.assertEqual(via_text.beach, 'north')
        # 只输短滩名、没有任何活动词：domain 路仍能给出本滩合规场次。
        only_beach = self.search(query='北沙')
        self.assertEqual({hit.row['key'] for hit in only_beach.hits}, {'north-1'})
        self.assertEqual(only_beach.route_counts['lexical'], 0)
        self.assertGreaterEqual(only_beach.route_counts['domain'], 1)

    def test_local_idf_keeps_rare_word_from_dominating_small_beach_ranking(self):
        # 小滩 north 只有两张卡；「夜光」在全局是少数词，但本滩内两张卡都含它，
        # 本滩口径下不再稀有，不能把撞词场次推到前面。
        rows = (
            card('north-topic', 'north', '夜光风筝主题场', '夜光风筝主题夜场，夜光表演。', ['风筝', '夜光']),
            card('north-glow', 'north', '夜光亲子训练场', '夜光风筝亲子训练，夜光教学。', ['风筝', '夜光']),
            card('outer-1', 'outer', '外堤软翼场', '外堤海岸风筝软翼场相对顺风。', ['海岸', '风筝']),
            card('outer-2', 'outer', '外堤海岸场', '海岸风筝放线场。', ['海岸', '风筝']),
            card('outer-3', 'outer', '外堤风筝场', '风筝冲浪训练场地。', ['风筝']),
        )
        self.build_catalog(rows)
        scoped = self.search(query='夜光 风筝', beach='north')
        self.assertEqual({hit.row['key'] for hit in scoped.hits}, {'north-topic', 'north-glow'})
        # 同样输入必须复现同一排位。
        again = self.search(query='夜光 风筝', beach='north')
        self.assertEqual([hit.row['key'] for hit in again.hits],
                         [hit.row['key'] for hit in scoped.hits])
        local = Postings([row for row in rows if row['fields']['beach'] == 'north'])
        global_index = Postings(list(rows))
        # 本滩内 df=2/2，IDF 分量 0.5；全局 df=2/5，分量 0.8——稀有度按本滩统计。
        self.assertEqual(local.rare_weight('夜光'), 0.5)
        self.assertEqual(global_index.rare_weight('夜光'), 0.8)
        self.assertAlmostEqual(local.rare_weight('夜光'), local.rare_weight('夜光'))
        self.assertGreater(global_index.rare_weight('夜光'), local.rare_weight('夜光') + 0.2)

    def test_other_beach_editions_leave_local_ranking_reproducible(self):
        north_rows = (
            card('north-1', 'north', '北沙滩亲子场', '海岸风筝北滩开放亲子体验。', ['海岸', '风筝']),
            card('north-2', 'north', '北沙滩夜光场', '夜光风筝北滩夜场。', ['风筝', '夜光']),
        )
        outer_rows = (
            card('outer-1', 'outer', '外堤软翼场', '外堤海岸风筝软翼场。', ['海岸', '风筝']),
        )
        self.build_catalog((*north_rows, *outer_rows))
        before = self.search(query='风筝 夜光', beach='north')
        before_order = [hit.row['key'] for hit in before.hits]
        before_score = {hit.row['key']: hit.score for hit in before.hits}
        # 只增其他海滩（outer）的目录，本滩一张卡都没动。
        staged = self.desk.stage({'batch': 'outer-only', 'rows': [
            card('outer-2', 'outer', '外堤夜光场', '外堤夜光风筝夜场。', ['风筝', '夜光']),
        ]})
        self.desk.release({'expected': 1, 'batch': staged['batch']})
        misses_after_publish = scoped_index.cache_info().misses
        after = self.search(query='风筝 夜光', beach='north')
        # 本滩索引内容键未变，直接复用缓存对象（不产生新的构建）。
        self.assertEqual(scoped_index.cache_info().misses, misses_after_publish)
        self.assertEqual([hit.row['key'] for hit in after.hits], before_order)
        self.assertEqual({hit.row['key']: hit.score for hit in after.hits}, before_score)

    def test_publish_and_withdraw_rebuild_only_the_affected_beach_index(self):
        rows = (
            card('north-1', 'north', '北沙滩亲子场', '海岸风筝北滩开放亲子体验。', ['海岸', '风筝']),
            card('outer-1', 'outer', '外堤软翼场', '外堤海岸风筝软翼场。', ['海岸', '风筝']),
        )
        self.build_catalog(rows)
        self.search(query='风筝', beach='north')
        self.search(query='风筝', beach='outer')
        # 撤掉北滩的卡，下一次查询立刻读到本滩变更（read-after-write）。
        withdrawal = self.desk.stage({'batch': 'north-pull', 'rows': [
            {'key': 'north-1', 'revision': 3, 'withdraw': True},
        ]})
        self.desk.release({'expected': 1, 'batch': withdrawal['batch']})
        pulled = self.search(query='风筝', beach='north')
        self.assertEqual(pulled.hits, ())
        self.assertEqual(pulled.pool_size, 0)
        # 外滩未受影响：内容键不变，索引复用（不新增构建），结果照常返回。
        misses_before = scoped_index.cache_info().misses
        untouched = self.search(query='风筝', beach='outer')
        self.assertEqual({hit.row['key'] for hit in untouched.hits}, {'outer-1'})
        self.assertEqual(scoped_index.cache_info().misses, misses_before)

    def test_rank_fusion_remains_scale_invariant_for_scoped_lanes(self):
        raw = {'lexical': {'north-1': 2, 'north-2': 1}, 'prefix': {'north-2': 500, 'north-1': 2}}
        scaled = {'lexical': {'north-1': 2000, 'north-2': 1000},
                  'prefix': {'north-2': 500_000_000, 'north-1': 2_000_000}}
        self.assertEqual(rank_fuse(raw, 20), rank_fuse(scaled, 20))

    def test_rollback_keeps_directory_and_persistent_withdrawal(self):
        rows = (
            card('north-1', 'north', '北沙滩亲子场', '海岸风筝北滩。', ['风筝']),
            card('bay-1', 'north-bay', '北湾训练场', '北湾风筝。', ['风筝']),
        )
        self.build_catalog(rows)
        # 第 2 版撤掉北湾卡。
        pull = self.desk.stage({'batch': 'bay-pull', 'rows': [
            {'key': 'bay-1', 'revision': 3, 'withdraw': True},
        ]})
        self.desk.release({'expected': 1, 'batch': pull['batch']})
        # 回滚到第 1 版：撤场标记跨回滚保留，北湾不复活；但名册仍认识「北湾」并返回空。
        self.desk.restore({'expected': 2, 'target': 1, 'at': self.at})
        bay = self.search(query='北湾 风筝')
        self.assertEqual(bay.hits, ())
        self.assertEqual(bay.beach, 'north-bay')
        # 未撤的北滩照常返回。
        north = self.search(query='北沙 风筝')
        self.assertEqual({hit.row['key'] for hit in north.hits}, {'north-1'})
