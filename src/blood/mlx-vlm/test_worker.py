"""Deterministic checks without MLX imports or production configuration."""
import io
import os
from pathlib import Path
import struct
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
import worker as w


def field(kind,data):
    return struct.pack(">II",kind,len(data))+data


def request(data):
    return struct.pack(">BI",4,len(data))+data


def exchange(data,load):
    fd, writer = os.pipe()
    def feed():
        with os.fdopen(writer, "wb") as stream:
            stream.write(data)
    producer = Thread(target=feed)
    producer.start()
    try:
        out = io.BytesIO()
        w.serve(fd, out, load, False)
        return out.getvalue()
    finally:
        os.close(fd)
        producer.join()


class Check(unittest.TestCase):
    def test_admission_reasons(self):
        for level, sizes, code in [(0, [1], w.METRICS), (1, [], w.METRICS),
                                   (1, [0, 1], w.METRICS), (2, [1], w.PRESSURE),
                                   (1, [1, w.LIMIT - 1], w.BUDGET), (1, [1], 0)]:
            self.assertEqual(w.admission_failure(level, sizes), code)

    def test_reports_busy_without_spawning(self):
        with tempfile.TemporaryDirectory() as d, patch.object(w, 'LEASE', Path(d) / 'lock'), \
             patch.object(w, 'pressure', return_value=1), patch.object(w, 'footprint', return_value=1), \
             patch.object(w.select, 'select', return_value=([0], [], [])), \
             patch.object(w.subprocess, 'Popen') as launch:
            fd = w.acquire(w.LEASE)
            try:
                self.assertEqual(w.supervise(True), w.BUSY)
                launch.assert_not_called()
            finally:
                os.close(fd)

    def test_model_and_encoding_failures_are_distinct(self):
        def bad_model():
            raise OSError('private detail')
        with self.assertRaises(w.Refusal) as model:
            exchange(request(field(0, b'hello')), bad_model)
        self.assertEqual(model.exception.code, w.MODEL)
        class Bad:
            def encode(self, parts):
                raise RuntimeError('private detail')
        with self.assertRaises(w.Refusal) as encoding:
            exchange(request(field(0, b'hello')), Bad)
        self.assertEqual(encoding.exception.code, w.ENCODING)
        self.assertNotIn('private detail', str(encoding.exception))

    def test_fail_closed(self):
        for level,sizes in [(2,[1]),(0,[1]),(1,[0,4]),(1,[1,w.LIMIT-1]),(1,[])]:
            self.assertFalse(w.admitted(level,sizes))
        self.assertTrue(w.admitted(1,[1,w.LIMIT-2]))

    def test_before_import(self):
        for invalid in (b'\4',struct.pack('>BI',4,w.MAX_PACKET+1),request(b''),
                        request(field(42,b'x')),request(field(0,b'\xff')),
                        request(field(3,b'short')),request(field(2,b'0'*323)),
                        request(field(2,b'0'*322)*2),request(field(0,b'a'))[:-1]):
            with self.assertRaises(ValueError):
                exchange(invalid,lambda:self.fail('loaded on invalid request'))
        self.assertEqual(exchange(b'',lambda:self.fail('loaded on EOF')),b'')

    def test_once_rejects_empty_input(self):
        fd, writer = os.pipe()
        os.close(writer)
        try:
            with self.assertRaises(w.Refusal) as error:
                w.serve(fd, io.BytesIO(), lambda: self.fail('loaded on EOF'), True)
            self.assertEqual(error.exception.code, w.INVALID)
        finally:
            os.close(fd)

    def test_model_once(self):
        calls=[]
        class Fake:
            def encode(self,parts):
                return [1.]+[0.]*767
        out=exchange(request(field(0,b'hello'))*2,lambda:calls.append(1) or Fake())
        self.assertEqual(len(out),2*6149)
        self.assertEqual(calls,[1])

    def test_bad_vector(self):
        for v in ([1],[0.]*768,[float('nan')]*768,[float('inf')]*768):
            class Fake:
                def encode(self,parts):return v
            with self.assertRaises(ValueError):
                exchange(request(field(0,b'hello')),Fake)

    def test_busy(self):
        with tempfile.TemporaryDirectory() as d:
            lock=Path(d)/'lock'
            fd=w.acquire(lock)
            try:
                with self.assertRaises(BlockingIOError):w.acquire(lock)
            finally:
                os.close(fd)
            os.close(w.acquire(lock))

    def test_loader_waits_for_pins_even_when_imports_finish_first(self):
        import sys
        import threading
        import encoder
        for reject in (True, False):
            order = []
            imported = threading.Event()
            def verify(root):
                self.assertTrue(imported.wait(5))
                order.append('verified')
                if reject:
                    raise ValueError('bad weights')
            with patch.dict(os.environ, MAILCRAWL_VLM_MODEL='/synthetic', MAILCRAWL_VLM_PACKAGES=''), \
                 patch.object(sys, 'path', sys.path.copy()), patch.object(w, 'verify', verify), \
                 patch.object(encoder, 'Encoder', side_effect=lambda root: order.append('opened')), \
                 patch('importlib.import_module', side_effect=lambda name: imported.set()):
                if reject:
                    with self.assertRaisesRegex(ValueError, 'bad weights'):
                        w.load()
                    self.assertEqual(order, ['verified'])
                else:
                    w.load()
                    self.assertEqual(order, ['verified', 'opened'])

    def test_bad_checkpoint(self):
        with tempfile.TemporaryDirectory() as d, patch.object(w,'PIN',{'weights':'invalid'}):
            (Path(d)/'weights').write_bytes(b'x')
            with self.assertRaises(ValueError):w.verify(Path(d))

    def test_block_before_spawn(self):
        with patch.object(w,'pressure',return_value=2),patch.object(w,'footprint',return_value=1),patch.object(w.subprocess,'Popen') as launch:
            self.assertEqual(w.supervise(True),w.PRESSURE)
            launch.assert_not_called()

    def test_initial_missing_metrics_identifies_phase(self):
        with patch.object(w, 'pressure', return_value=0), \
             patch.object(w, 'footprint', return_value=1), \
             patch.object(w.subprocess, 'Popen') as launch:
            self.assertEqual(w.supervise(True), w.METRICS_INITIAL)
            launch.assert_not_called()

    def test_running_child_with_missing_metrics_is_stopped(self):
        with tempfile.TemporaryDirectory() as d, patch.object(w, 'LEASE', Path(d) / 'lock'), \
             patch.object(w, 'pressure', return_value=1), \
             patch.object(w, 'footprint', side_effect=[1, 1, 1, 1, 1, 1, 1, 0, 1, 1, 0]), \
             patch.object(w.select, 'select', return_value=([0], [], [])), \
             patch.object(w.os, 'write', return_value=1), \
             patch.object(w.time, 'sleep'), patch.object(w.subprocess, 'Popen') as launch:
            child = launch.return_value.__enter__.return_value
            child.pid = 99
            child.poll.return_value = None
            self.assertEqual(w.supervise(True), w.METRICS_MONITOR)
            child.kill.assert_called_once()
            child.wait.assert_called_once()

    def test_child_telemetry_and_gate_failures_identify_phase(self):
        with tempfile.TemporaryDirectory() as d, patch.object(w, 'LEASE', Path(d) / 'lock'), \
             patch.object(w.resource, 'setrlimit'):
            lease = w.acquire(w.LEASE)
            try:
                gate, writer = os.pipe()
                os.close(writer)
                with patch.object(w.sys, 'argv', ['worker', '_encode', str(lease), '1', str(gate), '-1']), \
                     patch.object(w, 'pressure', return_value=0):
                    self.assertEqual(w.main(), w.METRICS_CHILD)
                with patch.object(w.sys, 'argv', ['worker', '_encode', str(lease), '1', str(gate), '-1']), \
                     patch.object(w, 'pressure', return_value=1):
                    self.assertEqual(w.main(), w.METRICS_GATE)
            finally:
                os.close(lease)

    def test_transient_zero_child_metric_before_gate(self):
        with tempfile.TemporaryDirectory() as d, patch.object(w, 'LEASE', Path(d) / 'lock'), \
             patch.object(w, 'pressure', return_value=1), \
             patch.object(w, 'footprint', side_effect=[1, 1, 1, 1, 0, 1, 1, 1]), \
             patch.object(w.select, 'select', return_value=([0], [], [])), \
             patch.object(w.os, 'write', return_value=1) as gate, \
             patch.object(w.time, 'sleep'), patch.object(w.subprocess, 'Popen') as launch:
            child = launch.return_value.__enter__.return_value
            child.pid = 99
            child.poll.side_effect = [None, None, None, None, w.INVALID, w.INVALID]
            child.returncode = w.INVALID
            self.assertEqual(w.supervise(True), w.INVALID)
            gate.assert_called_once()
            child.kill.assert_not_called()

    def test_zero_metric_on_exit_returns_child_status(self):
        with tempfile.TemporaryDirectory() as d, patch.object(w, 'LEASE', Path(d) / 'lock'), \
             patch.object(w, 'pressure', return_value=1), \
             patch.object(w, 'footprint', side_effect=[1, 1, 1, 1, 1, 1, 1, 0]), \
             patch.object(w.select, 'select', return_value=([0], [], [])), \
             patch.object(w.os, 'write', return_value=1), \
             patch.object(w.time, 'sleep'), patch.object(w.subprocess, 'Popen') as launch:
            child = launch.return_value.__enter__.return_value
            child.pid = 99
            child.poll.side_effect = [None, None, None, None, w.INVALID, w.INVALID]
            child.returncode = w.INVALID
            self.assertEqual(w.supervise(True), w.INVALID)
            child.kill.assert_not_called()

    def test_child_exit_during_second_metric_sample_returns_status(self):
        with tempfile.TemporaryDirectory() as d, patch.object(w, 'LEASE', Path(d) / 'lock'), \
             patch.object(w, 'pressure', return_value=1), \
             patch.object(w, 'footprint', side_effect=[1, 1, 1, 1, 1, 1, 1, 0, 1, 1, 0]), \
             patch.object(w.select, 'select', return_value=([0], [], [])), \
             patch.object(w.os, 'write', return_value=1), \
             patch.object(w.time, 'sleep'), patch.object(w.subprocess, 'Popen') as launch:
            child = launch.return_value.__enter__.return_value
            child.pid = 99
            child.poll.side_effect = [None, None, None, None, None, w.INVALID, w.INVALID]
            child.returncode = w.INVALID
            self.assertEqual(w.supervise(True), w.INVALID)
            child.kill.assert_not_called()

    def test_acknowledged_exit_and_guards(self):
        from unittest.mock import MagicMock
        for case, expected in [('exit', 0), ('timeout', w.METRICS_MONITOR),
                               ('pressure', w.PRESSURE), ('owner_metric', w.METRICS_MONITOR),
                               ('budget', w.BUDGET), ('owner', w.OWNER)]:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as d:
                clock, samples, gate_copies = [0.0], [0], []
                child = MagicMock(pid=99, returncode=0)
                child.__enter__.return_value = child
                child.poll.side_effect = lambda: 0 if case == 'exit' and samples[0] >= 4 else None
                def launch(cmd, **kwargs):
                    gate_copies.append(os.dup(int(cmd[-2])))
                    os.write(int(cmd[-1]), b'1')
                    return child
                def footprint(pid):
                    if pid == 99:
                        samples[0] += 1
                        return 1 if samples[0] == 1 else 0
                    if samples[0] >= 2 and case == 'owner_metric' and pid == 123:
                        return 0
                    if samples[0] >= 2 and case == 'budget':
                        return w.LIMIT
                    return 1
                def sleep(seconds):
                    clock[0] += seconds
                with patch.object(w, 'LEASE', Path(d) / 'lock'), \
                     patch.object(w.os, 'getppid', side_effect=lambda: 124 if case == 'owner' and samples[0] >= 2 else 123), \
                     patch.object(w, 'footprint', side_effect=footprint), \
                     patch.object(w, 'pressure', side_effect=lambda: 2 if case == 'pressure' and samples[0] >= 2 else 1), \
                     patch.object(w.select, 'select', return_value=([0], [], [])), \
                     patch.object(w.time, 'monotonic', side_effect=lambda: clock[0]), \
                     patch.object(w.time, 'sleep', side_effect=sleep), \
                     patch.object(w.subprocess, 'Popen', side_effect=launch):
                    self.assertEqual(w.supervise(True), expected)
                os.close(gate_copies[0])
                child.wait.assert_called_once()
                if case == 'exit':
                    child.kill.assert_not_called()
                else:
                    child.kill.assert_called_once()
                os.close(w.acquire(Path(d) / 'lock'))

    def test_child_acknowledges_only_successful_serve(self):
        for succeeds in (True, False):
            with self.subTest(succeeds=succeeds), tempfile.TemporaryDirectory() as d, \
                 patch.object(w, 'LEASE', Path(d) / 'lock'), patch.object(w.resource, 'setrlimit'), \
                 patch.object(w, 'pressure', return_value=1):
                lease = w.acquire(w.LEASE)
                gate, gate_writer = os.pipe()
                done, done_writer = os.pipe()
                os.write(gate_writer, b'1')
                os.close(gate_writer)
                try:
                    with patch.object(w.sys, 'argv', ['worker', '_encode', str(lease), '1', str(gate), str(done_writer)]), \
                         patch.object(w, 'serve', side_effect=None if succeeds else w.Refusal(w.ENCODING)):
                        if succeeds:
                            self.assertEqual(w.main(), 0)
                        else:
                            with self.assertRaises(w.Refusal):
                                w.main()
                    self.assertEqual(os.read(done, 1), b'1' if succeeds else b'')
                finally:
                    os.close(done)
                    os.close(lease)

    def test_stop_own_child_under_pressure(self):
        with tempfile.TemporaryDirectory() as d, patch.object(w,'LEASE',Path(d)/'lock'), \
             patch.object(w,'pressure',side_effect=[1,2]),patch.object(w,'footprint',return_value=1), \
             patch.object(w.select,'select',return_value=([0],[],[])),patch.object(w.subprocess,'Popen') as launch:
            child=launch.return_value.__enter__.return_value
            child.pid=99
            child.poll.return_value=None
            self.assertEqual(w.supervise(True),w.PRESSURE)
            child.kill.assert_called_once()
            child.wait.assert_called_once()
            os.close(w.acquire(w.LEASE))


if __name__=='__main__':unittest.main()
