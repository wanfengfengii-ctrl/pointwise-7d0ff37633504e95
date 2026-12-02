from concurrent.futures import ThreadPoolExecutor

from swimcore import Problem
from tests.support import ENTRIES, MeetCase, swimmers

PROJECT = 'P'
BOOK = {'project': PROJECT, 'book': 'B'}
ISSUE = {'project': PROJECT, 'request': 'S'}
CONCEDE = {'project': PROJECT, 'competitor': 'A', 'request': 'C'}


class SwimoffCase(MeetCase):
    def open_project(self, *, swimoff=True, times=(30000, 30000, 32000, 33000, 34000), capacity=2,
                     entries=None):
        entries = ENTRIES if entries is None else entries
        published = self.meet.result('setup', project=PROJECT, capacity=capacity,
                                     entries=entries, swimoff=swimoff)
        for attempt, ms in enumerate(times, 1):
            self.reading(attempt, ms, PROJECT)
        return self.meet.result('publish', project=PROJECT, batch='V1')

    def run_group(self, group, marks, project=PROJECT, request=None):
        card = self.card(group, project)['card']
        run = self.meet.site('launch', project=project, group=group, card=card,
                             request=request or f'L{group}')
        return run, [self.finish(run, lane, ms) for lane, ms in enumerate(marks, 1)]

    def ready_tie(self, *, times=(30000, 30000, 32000, 33000, 34000), second=(30400, 30500)):
        published = self.open_project(times=times)
        # The preliminary seed decides the two cards; first group must tie at the final.
        self.assertEqual('confirmed', published['state'])
        first, first_finishes = self.run_group(1, (30000, 30000))
        second_run, second_finishes = self.run_group(2, second)
        return {'first': first, 'first_finishes': first_finishes,
                'second': second_run, 'second_finishes': second_finishes}

    def issue(self):
        return self.meet.result('swimoff', **ISSUE)


class SwimoffSetupTests(SwimoffCase):
    def test_setup_option_locked_after_open(self):
        self.setup_project()
        with self.assertRaises(Problem) as caught:
            self.meet.result('setup', project=PROJECT, capacity=2, entries=ENTRIES, swimoff=True)
        self.assertEqual((409, 'configuration_conflict'), (caught.exception.status, caught.exception.code))
        self.meet.result('setup', project=PROJECT, capacity=2, entries=ENTRIES)
        with self.assertRaises(Problem) as caught:
            self.meet.result('setup', project=PROJECT, capacity=2, entries=ENTRIES, swimoff='yes')
        self.assertEqual((400, 'invalid_swimoff'), (caught.exception.status, caught.exception.code))

    def test_disabled_event_keeps_old_book(self):
        self.setup_project()
        for attempt, ms in enumerate((30000, 30000, 32000, 33000, 34000), 1):
            self.reading(attempt, ms)
        published = self.meet.result('publish', project=PROJECT, batch='V1')
        self.assertEqual('confirmed', published['state'])
        first, _ = self.run_group(1, (30000, 30000))
        second, _ = self.run_group(2, (30400, 30500))
        for route, payload in (('swimoff', ISSUE), ('swimoff_concede', CONCEDE),
                               ('swimoff_status', {'project': PROJECT})):
            self.assert_problem(409, 'swimoff_not_enabled', self.meet.result, route, **payload)
        book = self.meet.result('close', **BOOK)
        self.assertNotIn('swimoff', book)
        self.assertEqual([1, 1], [lane['place'] for lane in book['heats'][0]['lanes']])
        self.assertEqual(second['run_id'], book['heats'][1]['run_id'])


class SwimoffTriggerTests(SwimoffCase):
    def test_three_way_tie_closes_normally(self):
        entries = [{'competitor': name, 'attempt': attempt}
                   for attempt, name in enumerate('ABCDEF', 1)]
        published = self.open_project(times=(30000, 31000, 32000, 33000, 34000, 35000),
                                      capacity=3, entries=entries)
        self.assertEqual('confirmed', published['state'])
        first, _ = self.run_group(1, (30000, 30000, 30000))
        self.run_group(2, (31000, 32000, 33000))
        self.assert_problem(409, 'swimoff_not_triggered', self.issue)
        book = self.meet.result('close', **BOOK)
        self.assertNotIn('swimoff', book)

    def test_unique_winner_and_all_unfinished(self):
        for marks in ((30000, 31000), (None, None)):
            with self.subTest(marks=marks):
                self.setUp()
                self.open_project(times=(30000, 31000, 32000, 33000, 34000))
                first, _ = self.run_group(1, marks)
                self.run_group(2, (30400, 30500))
                self.assert_problem(409, 'swimoff_not_triggered', self.issue)
                book = self.meet.result('close', **BOOK)
                self.assertNotIn('swimoff', book)
                self.meet.close()

    def test_second_group_untouched(self):
        race = self.ready_tie()
        card = self.issue()
        launch = self.meet.site('swimoff_launch', project=PROJECT, card=card['card'], request='W')
        self.finish(launch, 1, 30100)
        self.finish(launch, 2, 30200)
        book = self.meet.result('close', **BOOK)
        self.assertEqual([list('CD'), [1, 2]],
                         [swimmers(book['heats'][1]), [lane['place'] for lane in book['heats'][1]['lanes']]])
        self.assertEqual(race['second']['run_id'], book['heats'][1]['run_id'])

    def test_lane_order_uses_original_lanes(self):
        entries = [{'competitor': name, 'attempt': attempt}
                   for attempt, name in enumerate('ABCDEF', 1)]
        published = self.open_project(times=(30000, 31000, 32000, 33000, 34000, 35000),
                                      capacity=3, entries=entries)
        self.assertEqual('confirmed', published['state'])
        first, finishes = self.run_group(1, (30000, 31000, 30000))
        card = self.issue()
        self.assertEqual([{'lane': 1, 'competitor': finishes[0]['competitor']},
                          {'lane': 3, 'competitor': finishes[2]['competitor']}], card['lanes'])
        self.assertEqual([finishes[0]['finish_id'], finishes[2]['finish_id']],
                         card['original_finish_ids'])
        self.assertEqual({'project': PROJECT, 'card': card['card'], 'request': 'S', 'lanes': card['lanes'],
                          'original_finish_ids': card['original_finish_ids'], 'state': 'installed'},
                         {key: card[key] for key in ('project', 'card', 'request', 'lanes',
                                                     'original_finish_ids', 'state')})
        launch = self.meet.site('swimoff_launch', project=PROJECT, card=card['card'], request='W')
        self.assertEqual([1, 3], [lane['lane'] for lane in launch['lanes']])
        self.assertNotEqual(launch['run_id'], first['run_id'])
        self.assertEqual(first['run_id'], self.meet.site('runs', project=PROJECT)['runs'][0]['run_id'])


class SwimoffRaceTests(SwimoffCase):
    def test_concurrent_issue_has_one_card(self):
        race = self.ready_tie()
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(self.issue) for _ in range(2)]
            results, conflicts = [], []
            for future in futures:
                try:
                    results.append(future.result(timeout=6))
                except Problem as error:
                    conflicts.append((error.status, error.code))
        self.assertEqual([], conflicts)
        self.assertEqual(2, len(results))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], self.issue())

    def test_dropped_install_reply_resumes(self):
        race = self.ready_tie()
        self.meet.drop_next_reply('install_swimoff')
        pending = self.issue()
        self.assertEqual('pending', pending['state'])
        installed = self.issue()
        self.assertEqual('installed', installed['state'])
        self.assertEqual(pending['card'], installed['card'])
        self.assertEqual(pending['lanes'], installed['lanes'])

    def settle(self, marks):
        race = self.ready_tie()
        race = self.ready_tie()
        card = self.issue()
        launch = self.meet.site('swimoff_launch', project=PROJECT, card=card['card'], request='W')
        receipts = [self.finish(launch, lane, ms) for lane, ms in enumerate(marks, 1)]
        book = self.meet.result('close', **BOOK)
        allocation = book['swimoff']
        self.assertEqual({'A', 'B'}, {lane['competitor'] for lane in card['lanes']})
        self.assertEqual(card['original_finish_ids'], allocation['original_finish_ids'])
        self.assertEqual(launch['run_id'], allocation['run']['run_id'])
        self.assertEqual(receipts, allocation['finishes'])
        self.assertIsNone(allocation['concession'])
        self.assertEqual([1, 1], [lane['place'] for lane in book['heats'][0]['lanes']])
        return allocation

    def test_fastest_takes_seat(self):
        self.assertEqual('A', self.settle((30100, 30200))['seat'])
        self.setUp()
        self.assertEqual('B', self.settle((30200, 30100))['seat'])
        self.setUp()
        self.assertEqual('B', self.settle((None, 30200))['seat'])
        self.setUp()
        self.assertEqual('A', self.settle((30100, None))['seat'])

    def test_tie_or_both_dnf_leaves_seat_empty(self):
        self.assertIsNone(self.settle((30100, 30100))['seat'])
        self.setUp()
        self.assertIsNone(self.settle((None, None))['seat'])

    def test_close_pending_until_both_lanes_reported(self):
        race = self.ready_tie()
        card = self.issue()
        launch = self.meet.site('swimoff_launch', project=PROJECT, card=card['card'], request='W')
        self.finish(launch, 1, 30100)
        pending = self.meet.result('close', **BOOK)
        self.assertEqual('pending', pending['state'])
        self.assertEqual([{'run_id': launch['run_id'], 'lane': 2}], pending['missing'])
        self.assert_problem(404, 'unknown_book', self.meet.result, 'book', **BOOK)
        self.finish(launch, 2, 30200)
        book = self.meet.result('close', **BOOK)
        self.assertEqual('A', book['swimoff']['seat'])
        self.meet.restart()
        self.assertEqual(book, self.meet.result('book', **BOOK))
        self.assertEqual(book, self.meet.result('close', **BOOK))
        # The card is already installed, so the original request number replays it.
        self.assertEqual(card, self.meet.result('swimoff', **ISSUE))
        self.assert_problem(409, 'swimoff_request_conflict', self.meet.result, 'swimoff',
                            project=PROJECT, request='OTHER')

    def test_card_replay_and_conflict(self):
        race = self.ready_tie()
        first = self.issue()
        self.assertEqual(first, self.issue())
        self.assert_problem(409, 'swimoff_request_conflict', self.meet.result, 'swimoff',
                            project=PROJECT, request='OTHER')
        status = self.meet.result('swimoff_status', project=PROJECT)
        self.assertEqual(first['card'], status['card'])
        self.assertEqual('installed', status['installation'])

    def test_launch_request_replay_and_conflict(self):
        race = self.ready_tie()
        card = self.issue()
        launch = self.meet.site('swimoff_launch', project=PROJECT, card=card['card'], request='W')
        self.assertEqual(launch, self.meet.site('swimoff_launch', project=PROJECT,
                                                card=card['card'], request='W'))
        self.assert_problem(409, 'swimoff_launch_request_conflict', self.meet.site,
                            'swimoff_launch', project=PROJECT, card='other', request='W')
        self.assert_problem(409, 'swimoff_already_started', self.meet.site, 'swimoff_launch',
                            project=PROJECT, card=card['card'], request='LATE')
        self.assert_problem(409, 'swimoff_card_not_installed', self.meet.site, 'swimoff_launch',
                            project=PROJECT, card='bogus', request='LATE')

    def test_offsite_launch_when_results_down(self):
        race = self.ready_tie()
        card = self.issue()
        self.meet.site_jobs.close()
        self.meet.drop_next_reply('swimoff_launch')
        self.assert_problem(503, 'peer_unavailable', self.meet.via_relay, 'swimoff_launch',
                            project=PROJECT, card=card['card'], request='W')
        self.meet.restart()
        recovered = self.meet.site('swimoff_launch', project=PROJECT, card=card['card'], request='W')
        self.assertEqual(recovered['run_id'], f'{PROJECT}:swimoff:run')
        self.finish(recovered, 1, 30100)


class SwimoffConcessionTests(SwimoffCase):
    def test_concede_before_install(self):
        race = self.ready_tie()
        self.meet.site_jobs.close()
        concession = self.meet.result('swimoff_concede', **CONCEDE)
        self.assertEqual('B', concession['seat'])
        self.meet.restart()
        self.assert_problem(409, 'swimoff_concession_stands', self.issue)
        book = self.meet.result('close', **BOOK)
        allocation = book['swimoff']
        self.assertEqual('B', allocation['seat'])
        self.assertEqual(concession, allocation['concession'])
        self.assertIsNone(allocation['run'])
        self.assertEqual([], allocation['finishes'])
        self.assertEqual(concession, self.meet.result('swimoff_concede', **CONCEDE))
        self.assert_problem(409, 'swimoff_request_conflict', self.meet.result, 'swimoff_concede',
                            **{**CONCEDE, 'competitor': 'B'})
        self.assert_problem(409, 'swimoff_ineligible_conceder', self.meet.result, 'swimoff_concede',
                            project=PROJECT, competitor='C', request='Q')
        self.meet.restart()
        self.assertEqual(book, self.meet.result('book', **BOOK))

    def test_concede_after_install_needs_site_verdict(self):
        race = self.ready_tie()
        card = self.issue()
        self.meet.site_jobs.close()
        pending = self.meet.result('swimoff_concede', **CONCEDE)
        self.assertEqual('pending', pending['state'])
        self.assertEqual('B', pending['seat'])
        self.assertIsNone(self.meet.result('swimoff_status', project=PROJECT)['concession'])
        self.meet.restart()
        concession = self.meet.result('swimoff_concede', **CONCEDE)
        self.assertEqual('B', concession['seat'])
        self.assertNotIn('state', concession)
        self.meet.restart()
        self.assert_problem(409, 'swimoff_concession_stands', self.meet.site, 'swimoff_launch',
                            project=PROJECT, card=card['card'], request='W')
        book = self.meet.result('close', **BOOK)
        self.assertEqual('B', book['swimoff']['seat'])

    def test_launch_wins_over_concession(self):
        race = self.ready_tie()
        card = self.issue()
        launch = self.meet.site('swimoff_launch', project=PROJECT, card=card['card'], request='W')
        self.assert_problem(409, 'swimoff_launch_stands', self.meet.result, 'swimoff_concede', **CONCEDE)
        self.assertEqual(launch, self.meet.site('swimoff_launch', project=PROJECT,
                                                card=card['card'], request='W'))

    def test_late_install_cannot_revive_launch(self):
        race = self.ready_tie()
        pause = self.meet.pause_next_delivery('install_swimoff')
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.issue)
            try:
                self.assertTrue(pause.arrived.wait(3), 'missing swim-off delivery')
                self.assertEqual(f'{PROJECT}:swimoff', pause.payload['card'])
                status = self.meet.result('swimoff_status', project=PROJECT)
                self.assertEqual('pending', status['installation'])
                concession = self.meet.result('swimoff_concede', **CONCEDE)
                self.assertEqual('B', concession['seat'])
            finally:
                pause.released.set()
            installed = future.result(timeout=6)
        self.assertEqual('installed', installed['state'])
        self.assert_problem(409, 'swimoff_concession_stands', self.meet.site, 'swimoff_launch',
                            project=PROJECT, card=installed['card'], request='W')
        book = self.meet.result('close', **BOOK)
        self.assertEqual('B', book['swimoff']['seat'])
        self.assertIsNone(book['swimoff']['run'])

    def test_issue_while_site_down_then_concede(self):
        race = self.ready_tie()
        self.meet.site_jobs.close()
        pending_card = self.issue()
        self.assertEqual('pending', pending_card['state'])
        self.assertEqual(f'{PROJECT}:swimoff', pending_card['card'])
        pending_concession = self.meet.result('swimoff_concede', **CONCEDE)
        self.assertEqual('pending', pending_concession['state'])
        self.assertIsNone(self.meet.result('swimoff_status', project=PROJECT)['concession'])
        self.meet.restart()
        concession = self.meet.result('swimoff_concede', **CONCEDE)
        self.assertEqual('B', concession['seat'])
        self.assert_problem(409, 'swimoff_concession_stands', self.issue)
        book = self.meet.result('close', **BOOK)
        self.assertEqual('B', book['swimoff']['seat'])
        self.assertEqual(pending_card['original_finish_ids'],
                         book['swimoff']['original_finish_ids'])
        self.assertIsNone(book['swimoff']['run'])

    def test_launch_during_concession_delivery(self):
        race = self.ready_tie()
        card = self.issue()
        pause = self.meet.pause_next_delivery('swimoff_block')
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.meet.result, 'swimoff_concede', **CONCEDE)
            try:
                self.assertTrue(pause.arrived.wait(3), 'missing block delivery')
                # The site is still free to launch while the verdict is in flight.
                launch = self.meet.site('swimoff_launch', project=PROJECT,
                                        card=card['card'], request='W')
                self.assertEqual(launch['run_id'], f'{PROJECT}:swimoff:run')
            finally:
                pause.released.set()
            with self.assertRaises(Problem) as caught:
                future.result(timeout=6)
        self.assertEqual((409, 'swimoff_launch_stands'),
                         (caught.exception.status, caught.exception.code))
        self.assertIsNone(self.meet.result('swimoff_status', project=PROJECT)['concession'])
        self.finish(launch, 1, 30100)
        self.finish(launch, 2, 30200)
        self.assertEqual('A', self.meet.result('close', **BOOK)['swimoff']['seat'])

    def test_dropped_concession_reply(self):
        race = self.ready_tie()
        card = self.issue()
        self.meet.drop_next_reply('swimoff_block')
        pending = self.meet.result('swimoff_concede', **CONCEDE)
        self.assertEqual('pending', pending['state'])
        status = self.meet.result('swimoff_status', project=PROJECT)
        self.assertEqual('installed', status['installation'])
        self.assertIsNone(status['concession'])
        self.meet.restart()
        concession = self.meet.result('swimoff_concede', **CONCEDE)
        self.assertEqual('B', concession['seat'])
        self.meet.restart()
        self.assert_problem(409, 'swimoff_concession_stands', self.meet.site, 'swimoff_launch',
                            project=PROJECT, card=card['card'], request='W')


class SwimoffMidCorrectionTests(SwimoffCase):
    def test_correction_after_both_groups_ran(self):
        race = self.ready_tie()
        self.finish(race['second'], 1, 30400)
        self.finish(race['second'], 2, 30500)
        revised = self.correction('R1', 'C', 29000)
        self.assertEqual('confirmed', revised['state'])
        self.assertEqual([list('AB'), list('CD')],
                         [swimmers(card) for card in revised['installation']['cards']])
        card = self.issue()
        launch = self.meet.site('swimoff_launch', project=PROJECT, card=card['card'], request='W')
        self.finish(launch, 1, 30100)
        self.finish(launch, 2, 30200)
        book = self.meet.result('close', **BOOK)
        self.assertEqual('A', book['swimoff']['seat'])
