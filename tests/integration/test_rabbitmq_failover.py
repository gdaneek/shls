"""Проверяет сохранность событий при аварии лидера очереди RabbitMQ и выбор нового лидера.
Отдельно проверяет переподключение worker после отказа его узла без перезапуска клиентов.
Аварийные сценарии включаются через CHECKERS_DISRUPTIVE=1.
"""

from contextlib import ExitStack
from ipaddress import IPv6Address
import json
import time
import unittest

from support import (BROKERS, DISRUPTIVE, api_exec, compose, crashed, create_game, inspect,
                     interruptible, kubectl, outbox_empty, queue, stopped, wait_for, worker_events, worker_uids)


def snapshot(service):
    pods = json.loads(kubectl("get", "pods", "-l", f"app={service}", "-o", "json"))["items"]
    replicas = {}
    for pod in pods:
        metadata = pod["metadata"]
        restarts = pod["status"]["containerStatuses"][0]["restartCount"]
        replicas[metadata["name"]] = metadata["uid"], restarts
    if len(replicas) != 2:
        raise RuntimeError(f"expected two {service} pods")
    return replicas


def consumer_hosts(node="rabbitmq"):
    connections = json.loads(compose("exec", "-T", node, "rabbitmqctl", "-q",
                                     "list_connections", "host", "user", "--formatter", "json"))

    def address(host):
        # rabbitmqctl encodes an IPv4-mapped IPv6 address as eight integers.
        if isinstance(host, list) and len(host) == 8:
            return str(IPv6Address(":".join(f"{part:x}" for part in host)).ipv4_mapped)
        return ".".join(map(str, host)) if isinstance(host, list) else host

    return [address(row["host"]) for row in connections if row["user"] == "consumer"]


class RabbitAccess(unittest.TestCase):
    def test_application_permissions(self):
        rows = json.loads(compose("exec", "-T", "rabbitmq", "rabbitmqctl", "-q",
                                  "list_permissions", "--formatter", "json"))
        permissions = {row["user"]: (row["configure"], row["write"], row["read"]) for row in rows}
        self.assertEqual(permissions["publisher"], ("^$", "^game[.]events$", "^$"))
        self.assertEqual(permissions["consumer"], ("^$", "^$", "^game[.]events[.]quorum$"))
        for pod in ("game-api-0", "game-api-1"):
            self.assertEqual(api_exec("printenv", "RABBITMQ_USER", pod=pod), "publisher")
        workers = worker_uids()
        self.assertEqual(len(workers), 2)
        for pod in workers:
            self.assertEqual(kubectl("exec", pod, "--", "printenv", "RABBITMQ_USER"), "consumer")


@DISRUPTIVE
class RabbitFailover(unittest.TestCase):
    def cluster_ready(self, node="rabbitmq"):
        def cluster():
            state = json.loads(compose("exec", "-T", node, "rabbitmqctl", "-q", "cluster_status", "--formatter", "json"))
            return len(state["running_nodes"]) == 3 and not state["partitions"]

        def replicas():
            state = queue(node)
            return state["type"] == "quorum" and len(state["members"]) == len(state["online"]) == 3

        def caught_up():
            rows = json.loads(compose("exec", "-T", node, "rabbitmq-queues", "-q", "quorum_status",
                                      "--vhost", "/", "game.events.quorum", "--formatter", "json"))
            return (len(rows) == 3 and all(row["Membership"] == "voter" and row["Raft State"] in
                                          ("leader", "follower") for row in rows)
                    and len({row["Commit Index"] for row in rows}) == 1)

        wait_for(cluster, seconds=60)
        wait_for(replicas, seconds=30)
        wait_for(caught_up, seconds=30)

    def test_leader_failure_preserves_confirmed_and_new_events(self):
        self.cluster_ready()
        leader = queue()["leader"]
        old = leader.removeprefix("rabbit@")
        self.assertIn(old, BROKERS)
        control = next(node for node in BROKERS if node != old)
        before = snapshot("game-api")
        # Stop the worker before crashing the leader, but resume it before the leader.
        with interruptible(), ExitStack() as failed_broker:
            with stopped("event-worker"):
                queued = create_game()["game_id"]
                wait_for(lambda: outbox_empty(queued))
                wait_for(lambda: queue()["messages"] >= 1)
                start = time.monotonic()
                failed_broker.enter_context(crashed(old))

                def elected():
                    state = queue(control)
                    return state["leader"] != leader and len(state["online"]) == 2

                wait_for(elected, seconds=30)
                wait_for(lambda: queue(control)["messages"] >= 1)
                new = create_game()["game_id"]
                wait_for(lambda: outbox_empty(new), seconds=30)
                wait_for(lambda: queue(control)["messages"] >= 2)
            for game in (queued, new):
                wait_for(lambda: worker_events(game), seconds=30)
            self.assertFalse(inspect(old)["State"]["Running"])
            self.assertEqual(snapshot("game-api"), before)
            elapsed = time.monotonic() - start
            self.assertLessEqual(elapsed, 60)
            print(f"Leader {leader} -> {queue(control)['leader']}; backlog/new event in {elapsed:.2f}s")
        self.cluster_ready(control)

    def test_consumer_reconnect_without_client_restarts(self):
        self.cluster_ready()
        addresses = consumer_hosts()
        self.assertEqual(len(addresses), 2)
        old = dict(zip(("10.10.3.3", "10.10.3.5", "10.10.3.6"), BROKERS))[addresses[0]]
        control = next(node for node in BROKERS if node != old)
        before = [snapshot(service) for service in ("game-api", "event-worker")]
        start = time.monotonic()
        with crashed(old):
            game = create_game()["game_id"]
            wait_for(lambda: worker_events(game), seconds=60)
            wait_for(lambda: outbox_empty(game))
            # One worker may have stayed connected throughout. Wait for both.
            def reconnected():
                hosts = consumer_hosts(control)
                return len(hosts) == 2 and addresses[0] not in hosts

            wait_for(reconnected, seconds=30)
            self.assertEqual([snapshot(service) for service in ("game-api", "event-worker")], before)
            self.assertFalse(inspect(old)["State"]["Running"])
            self.assertLessEqual(time.monotonic() - start, 60)
            print(f"Consumer reconnected after {old} crash in {time.monotonic() - start:.2f}s")
        self.cluster_ready()


if __name__ == "__main__":
    unittest.main(verbosity=2)
