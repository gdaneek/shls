"""Повторное применение схемы и откат транзакций в отдельной пустой БД."""

import unittest
import uuid

from support import ROOT, compose, primary, sql


class Schema(unittest.TestCase):
    def setUp(self):
        self.node = primary()
        self.database = "mini_checkers_schema_test_" + uuid.uuid4().hex
        compose("exec", "-T", self.node, "createdb", "-U", "mini_checkers", "-T", "template0", self.database)
        self.addCleanup(compose, "exec", "-T", self.node, "dropdb", "-U", "mini_checkers", self.database)

    def query(self, query):
        return sql(query, database=self.database, node=self.node)

    def apply_schema(self):
        compose("exec", "-T", self.node, "psql", "-X", "-v", "ON_ERROR_STOP=1", "-U", "mini_checkers",
                "-d", self.database, input_text=(ROOT / "infra/postgres/schema.sql").read_text())

    def test_legacy_upgrade_is_idempotent(self):
        self.query("""
            CREATE TABLE app_users (
                username text PRIMARY KEY,
                role text NOT NULL CHECK (role IN ('viewer', 'player', 'admin')),
                token_hash text NOT NULL UNIQUE);
            INSERT INTO app_users VALUES ('guest', 'viewer', repeat('a', 64)),
                                         ('operator', 'admin', repeat('b', 64));
        """)
        self.apply_schema()
        self.apply_schema()
        self.assertEqual(self.query("SELECT role IS NULL, token_hash = repeat('a', 64) "
                                    "FROM app_users WHERE username = 'guest'"), "t|t")
        self.assertEqual(self.query("SELECT role FROM app_users WHERE username = 'operator'"), "admin")

    def test_failed_system_message_rolls_back_the_entire_ban(self):
        self.apply_schema()
        game = str(uuid.uuid4())
        self.query(f"""
            INSERT INTO app_users VALUES ('referee', 'moderator', repeat('a', 64)),
                                         ('alice', 'player', repeat('b', 64));
            INSERT INTO games (id, status, board, current_turn) VALUES
                ('{game}', 'active', repeat('.', 64), 'white');
            INSERT INTO game_players VALUES ('{game}', 'white', 'test', 'alice');
            ALTER TABLE game_messages ADD CONSTRAINT fail_notice CHECK (type <> 'system');
        """)
        with self.assertRaisesRegex(RuntimeError, "fail_notice"):
            self.query(f"SELECT issue_ban('referee', 'alice', '{game}', 'test', 'rollback')")
        self.assertEqual(self.query("SELECT status, version, (SELECT count(*) FROM user_bans), "
                                    "(SELECT count(*) FROM outbox_events) FROM games"), "active|1|0|0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
