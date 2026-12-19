"""Восстановление контейнеров и restart policy при прерывании теста."""

import signal
import unittest
from unittest import mock

import support


class Cleanup(unittest.TestCase):
    def test_crash_restores_policy_even_if_start_fails(self):
        before = {"Id": "broker-id", "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}}}
        down = {"State": {"Running": False, "ExitCode": 137}}

        def command(*args, **kwargs):
            if args[:2] == ("docker", "start"):
                raise RuntimeError("start failed")

        with mock.patch.object(support, "inspect", side_effect=[before, down]), \
             mock.patch.object(support, "compose"), \
             mock.patch.object(support, "run", side_effect=command) as run:
            with self.assertRaisesRegex(RuntimeError, "start failed"):
                with support.crashed("rabbitmq"):
                    raise AssertionError("delivery failed")
            self.assertEqual(run.call_args, mock.call("docker", "update", "--restart=unless-stopped", "broker-id"))

    def test_sigterm_unwinds_cleanup_and_restores_handler(self):
        previous = signal.getsignal(signal.SIGTERM)
        with mock.patch.object(support, "container_id", return_value="redis-id"), \
             mock.patch.object(support, "compose"), mock.patch.object(support, "run") as run:
            with self.assertRaises(KeyboardInterrupt):
                with support.stopped("redis"):
                    signal.raise_signal(signal.SIGTERM)
            run.assert_called_once_with("docker", "start", "redis-id", timeout=90)
        self.assertEqual(signal.getsignal(signal.SIGTERM), previous)


if __name__ == "__main__":
    unittest.main(verbosity=2)
