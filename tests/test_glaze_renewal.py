from glazebench.domain import InputError
from glazebench.engine import FiringDesk
from tests.runtime_data import CaseData


def extra_card(identifier, tile):
    """一张与原查询完全相容、可被检索和试片核验接受的釉卡。"""
    return {'id': identifier, 'label': 'Celadon satin ' + identifier, 'group': 'green',
            'text': 'celadon satin', 'tags': ['celadon', 'satin'], 'roles': [],
            'begin': 9600, 'until': 21600,
            'meta': {'profiles': ['oxidation'], 'range': [1180, 1240], 'tile_ref': tile,
                     'lot': 'L' + identifier, 'clay_bodies': ['smooth-stoneware'],
                     'finish': 'satin', 'trial_at': 10800, 'quality': 0.8, 'checks': 10,
                     'zone': 'shared-kiln', 'distance': 5}}


class TestRenewal(CaseData):
    def setUp(self):
        super().setUp()
        self.renewal_body = {'context': self.request['context']}

    def renew(self, origin):
        return self.desk.renew({'receipt': origin, **self.renewal_body}, self.actor)

    def seed_three_candidates(self):
        # 事件时间严格递增，避免被“事件早于当前绑定”规则隔离。
        clock = self.demo['clock']
        upserts = [{'action': 'upsert', 'id': 'glz-a1', 'at': clock - 10,
                    'record': extra_card('glz-a1', 'T-1')},
                   {'action': 'upsert', 'id': 'glz-a2', 'at': clock - 9,
                    'record': extra_card('glz-a2', 'T-2')}]
        self.desk.publish({'expected_cursor': 1, 'effective': clock, 'patch': {'changes': upserts}})
        return self.desk.decide(self.request, self.actor)

    def withdraw(self, expected_cursor, identifier):
        clock = self.demo['clock']
        self.desk.publish({'expected_cursor': expected_cursor, 'effective': clock,
                           'patch': {'changes': [
                               {'action': 'withdraw', 'id': identifier, 'at': clock - 1}]}})

    def test_preferred_still_live_signs_that_batch(self):
        original = self.desk.decide(self.request, self.actor)
        renewed = self.renew(original['receipt'])
        self.assertEqual(renewed['status'], 'renew-test-tile')
        self.assertEqual([item['id'] for item in renewed['items']],
                         [item['id'] for item in original['items']])
        self.assertEqual(renewed['details']['renewal_reason'], 'renew-preferred-tile')
        self.assertEqual(renewed['origin_receipt'], original['receipt'])

    def test_single_recommended_batch_renews_that_batch_when_collectable(self):
        # 原单只推荐一批且现在仍可领：续单直接签那一批。
        original = self.desk.decide(self.request, self.actor)
        self.assertEqual(len(original['items']), 1)
        renewed = self.renew(original['receipt'])
        self.assertEqual([item['id'] for item in renewed['items']], ['glz-03'])

    def test_retry_on_same_catalog_does_not_reissue(self):
        original = self.desk.decide(self.request, self.actor)
        first = self.renew(original['receipt'])
        # 隔班重试（时钟相同、目录未变）仍拿回原回执，不重复签发。
        second = self.renew(original['receipt'])
        self.assertEqual(second, first)
        self.assertEqual(second['receipt'], first['receipt'])

    def test_renewal_survives_service_restart(self):
        original = self.desk.decide(self.request, self.actor)
        first = self.renew(original['receipt'])
        restarted = FiringDesk(self.path, self.desk.clock)
        self.assertEqual(restarted.renew({'receipt': original['receipt'], **self.renewal_body},
                                         self.actor), first)

    def test_multiple_alternatives_wait_for_code_confirmation(self):
        original = self.seed_three_candidates()
        self.assertEqual([item['id'] for item in original['items']],
                         ['glz-03', 'glz-a1', 'glz-a2'])
        # 首选停用，仍有多款备选：师傅未补明代号，转人工以免发错釉。
        self.withdraw(2, 'glz-03')
        renewed = self.renew(original['receipt'])
        self.assertEqual(renewed['status'], 'manual-review')
        self.assertEqual(renewed['checks'], ['await-glaze-code-confirmation'])
        self.assertEqual(renewed['items'], [])
        self.assertEqual(renewed['details']['candidates'], ['glz-a1', 'glz-a2'])
        self.assertEqual(renewed['details']['uncollectable'], {'glz-03': 'record-withdrawn'})

    def test_only_remaining_alternative_is_issued_directly(self):
        original = self.seed_three_candidates()
        self.withdraw(2, 'glz-03')
        self.withdraw(3, 'glz-a1')
        # 只剩唯一可领备选：续单直接备料赶上开窑。
        renewed = self.renew(original['receipt'])
        self.assertEqual(renewed['status'], 'renew-test-tile')
        self.assertEqual([item['id'] for item in renewed['items']], ['glz-a2'])
        self.assertEqual(renewed['details']['renewal_reason'], 'renew-only-available-tile')
        # 失效试片不得进入新签回执。
        self.assertNotIn('glz-03', [item['id'] for item in renewed['items']])
        self.assertNotIn('glz-a1', [item['id'] for item in renewed['items']])

    def test_no_collectable_tile_asks_for_a_new_firing(self):
        original = self.seed_three_candidates()
        self.withdraw(2, 'glz-03')
        self.withdraw(3, 'glz-a1')
        clock = self.demo['clock']
        self.desk.publish({'expected_cursor': 4, 'effective': clock, 'patch': {'holds': [
            {'id': 'glz-a2', 'begin': clock, 'until': clock + 1000, 'reason': 'suspended'}]}})
        renewed = self.renew(original['receipt'])
        self.assertEqual(renewed['status'], 'manual-review')
        self.assertEqual(renewed['checks'], ['fire-a-new-test-tile'])
        self.assertEqual(renewed['items'], [])
        self.assertEqual(renewed['exclusions']['tile-under-hold'], 1)

    def test_withdrawn_record_never_enters_new_receipt(self):
        original = self.seed_three_candidates()
        self.withdraw(2, 'glz-03')
        self.withdraw(3, 'glz-a1')
        renewed = self.renew(original['receipt'])
        issued = {item['id'] for item in renewed['items']}
        self.assertEqual(issued, {'glz-a2'})
        self.assertNotIn('glz-03', issued)
        # 停用规则更新后，失效试片只出现在排除归因里。
        self.assertIn('glz-03', renewed['details']['uncollectable'])

    def test_changed_catalog_re_adjudicates_but_retry_stays_idempotent(self):
        original = self.seed_three_candidates()
        self.withdraw(2, 'glz-03')
        manual = self.renew(original['receipt'])
        self.assertEqual(manual['status'], 'manual-review')
        # 同游标重试仍是同一张回执。
        self.assertEqual(self.renew(original['receipt']), manual)
        # 目录再次更新到唯一备选：产生新的自动签发回执，而非沿用人工结论。
        self.withdraw(3, 'glz-a1')
        auto = self.renew(original['receipt'])
        self.assertEqual(auto['status'], 'renew-test-tile')
        self.assertNotEqual(auto['receipt'], manual['receipt'])

    def test_unknown_receipt_is_rejected(self):
        with self.assertRaisesRegex(InputError, 'original receipt is unknown'):
            self.renew('not-a-real-receipt-token')

    def test_renewal_requires_receipt_token(self):
        with self.assertRaisesRegex(InputError, 'renewal requires the original receipt token'):
            self.desk.renew({'context': self.request['context']}, self.actor)

    def test_distinct_actor_owns_distinct_renewal(self):
        from glazebench.domain import FiringOperator
        original = self.desk.decide(self.request, self.actor)
        mine = self.renew(original['receipt'])
        other_actor = FiringOperator('second-person', self.actor.roles, True)
        # 另一操作者查不到不属于自己的原回执。
        with self.assertRaisesRegex(InputError, 'original receipt is unknown'):
            self.desk.renew({'receipt': original['receipt'], **self.renewal_body}, other_actor)
        other_receipt = self.desk.decide(self.request, other_actor)
        other_renewal = self.desk.renew({'receipt': other_receipt['receipt'], **self.renewal_body},
                                        other_actor)
        self.assertNotEqual(other_renewal['receipt'], mine['receipt'])
