import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import watchdog as w


class WatchdogTests(unittest.TestCase):
    def test_cooldown_and_transient_failure(self):
        state = {}
        for t, result, expected in [(0,'failed',False), (60,'healthy',False), (120,'failed',False),
                                    (180,'failed',False), (240,'failed',True), (839,'failed',False),
                                    (840,'failed',True), (900,'probe-config-error',False)]:
            state, action = w.decide(state, result, t)
            self.assertEqual(action, expected)
        self.assertEqual(state['failures'], 0)

    def test_rescan_calls_local_registry_and_checks_response(self):
        for status, body, expected in [(200,b'{"added":2}',{'added':2}), (200,b'{"added":0}',{'added':0}),
                                       (403,b'',{'error':'HTTP 403'}), (200,b'{"added":true}',{'error':'unexpected rescan response'}),
                                       (200,b'not JSON',{'error':'JSONDecodeError'})]:
            with self.subTest(status=status, body=body), patch.object(w.http.client,'HTTPConnection') as factory:
                conn = factory.return_value
                conn.getresponse.return_value = Mock(status=status, read=Mock(return_value=body))
                self.assertEqual(w.rescan_catalog(), expected)
                factory.assert_called_once_with('127.0.0.1', w.PORT, timeout=10)
                conn.request.assert_called_once_with('POST', '/v1/models/rescan', body=b'')
                conn.close.assert_called_once()

    def test_every_healthy_tick_rescans_even_after_error(self):
        with tempfile.TemporaryDirectory() as d, patch.object(w,'ROOT',Path(d)), \
             patch.object(w,'probe',side_effect=['healthy']*4+['failed']), patch.object(w,'recover') as recover, \
             patch.object(w,'rescan_catalog',side_effect=[{'error':'HTTP 503'}]*3+[{'added':1}]) as scan:
            for _ in range(3):
                w.main()
            path = Path(d,'state.json')
            state = json.loads(path.read_text())
            self.assertEqual((state['failures'],state['status'],state['last_rescan']['error']), (0,'healthy','HTTP 503'))
            w.main(); w.main()
            Path(d,'paused').touch(); w.main()
            self.assertEqual(scan.call_count,4)
            self.assertEqual(json.loads(path.read_text())['last_rescan']['added'],1)
            recover.assert_not_called()

    def test_select_only_app_tree_and_verified_orphan_listener(self):
        rows = {1:(0,(),w.CORE), 2:(1,(),w.SERVER), 3:(999,(),w.SERVER)}
        self.assertEqual(w.targets(rows, {2}), [1,2])
        self.assertEqual(w.targets({7:(1,(),w.SERVER)}, {7}), [7])
        for unsafe in ({3}, {55}):
            with self.assertRaises(RuntimeError):
                w.targets(rows, unsafe)

    def test_recheck_before_signalling(self):
        with patch.object(w,'probe',return_value='healthy'), patch.object(w.os,'kill') as kill:
            w.recover()
            kill.assert_not_called()

    def test_down_app_opens_without_signals(self):
        with patch.object(w,'probe',return_value='failed'), patch.object(w,'processes',return_value={}), \
             patch.object(w,'port_open',return_value=False), patch.object(w.os,'kill') as kill, \
             patch.object(w.subprocess,'run',side_effect=[Mock(returncode=1,stdout=''), Mock()]) as run:
            self.assertEqual(w.recover(),'app launch requested')
            kill.assert_not_called()
            self.assertEqual(run.call_args.args[0], ['/usr/bin/open','-g','-a',w.APP])

    def test_occupied_port_without_owner_is_left_alone(self):
        with patch.object(w,'probe',return_value='failed'), patch.object(w,'port_open',return_value=True), \
             patch.object(w.subprocess,'run',return_value=Mock(returncode=1,stdout='')), patch.object(w.os,'kill') as kill:
            with self.assertRaisesRegex(RuntimeError,'unidentified'):
                w.recover()
            kill.assert_not_called()

    def test_hung_worker_escalation_spares_reused_pid(self):
        rows = {100:(1,('old',),w.CORE), 200:(100,('original',),w.SERVER)}
        signals = []

        def deliver(pid, sig):
            signals.append((pid, sig))
            if pid == 100:  # reused by another process, even with the same executable path
                rows[100] = (1,('new',),w.CORE)
            elif sig == w.signal.SIGKILL:
                del rows[pid]

        with patch.object(w,'probe',return_value='failed'), patch.object(w,'port_open',return_value=False), \
             patch.object(w,'processes',side_effect=lambda: dict(rows)), patch.object(w.os,'kill',side_effect=deliver), \
             patch.object(w.time,'monotonic',side_effect=[0,11,12]), \
             patch.object(w.subprocess,'run',side_effect=[Mock(returncode=0,stdout='200'), Mock()]):
            w.recover()
        self.assertEqual(signals, [(100,w.signal.SIGTERM),(200,w.signal.SIGTERM),(200,w.signal.SIGKILL)])

    def test_paused_and_failed_restart_persisted(self):
        with tempfile.TemporaryDirectory() as d, patch.object(w,'ROOT',Path(d)), \
             patch.object(w,'probe',return_value='failed') as probe, patch.object(w,'recover',side_effect=RuntimeError('test')) as recover:
            marker = Path(d,'paused'); marker.touch(); w.main(); probe.assert_not_called(); marker.unlink()
            w.main(); w.main()
            with self.assertRaisesRegex(RuntimeError,'test'):
                w.main()
            w.main(); recover.assert_called_once()
            self.assertEqual(json.loads(Path(d,'state.json').read_text())['last_action']['error'],'test')
