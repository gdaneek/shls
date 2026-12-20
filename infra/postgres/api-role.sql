-- Never assign the API password to a pre-existing privileged login.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mini_checkers_api') THEN
        CREATE ROLE mini_checkers_api LOGIN;
    ELSIF EXISTS (SELECT FROM pg_roles WHERE rolname = 'mini_checkers_api'
                  AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
       OR EXISTS (SELECT FROM pg_auth_members WHERE member = 'mini_checkers_api'::regrole) THEN
        RAISE EXCEPTION 'Unexpected privileges for mini_checkers_api';
    END IF;
END;
$$;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE :"DBNAME" TO mini_checkers_api;
GRANT USAGE ON SCHEMA public TO mini_checkers_api;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM mini_checkers_api;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM mini_checkers_api;
GRANT SELECT, INSERT ON app_users, games, game_players, moves, game_messages,
    user_bans, outbox_events TO mini_checkers_api;
GRANT SELECT ON ban_history TO mini_checkers_api;
GRANT UPDATE (role) ON app_users TO mini_checkers_api;
GRANT UPDATE (status, board, current_turn, version, updated_at, winner,
    capture_from, captured_cells, finish_reason) ON games TO mini_checkers_api;
GRANT UPDATE (expires_at, reviewed_by, reviewed_at, comment, lifted_by,
    lifted_at, lift_comment) ON user_bans TO mini_checkers_api;
GRANT USAGE ON SEQUENCE moves_id_seq, game_messages_id_seq,
    user_bans_id_seq, outbox_events_sequence_seq TO mini_checkers_api;

-- EventPublisher removes a row after the broker confirms publication.
GRANT DELETE ON outbox_events TO mini_checkers_api;
