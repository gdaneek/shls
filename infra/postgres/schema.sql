-- The Game API applies this file at startup; it also runs directly via psql.
-- Keep it a single DO statement: all changes are atomic, and Drogon receives
-- one result without needing a SQL statement parser or a migration framework.
DO $schema$
BEGIN
    CREATE TABLE IF NOT EXISTS app_users (
        username text PRIMARY KEY CHECK (username ~ '^[a-z][a-z0-9_-]{0,31}$'),
        role text CONSTRAINT account_role CHECK (role IN ('player', 'registrar', 'moderator', 'admin')),
        token_hash text NOT NULL UNIQUE CHECK (token_hash ~ '^[0-9a-f]{64}$')
    );

    -- Keep former viewer accounts without granting them any permissions.
    IF EXISTS (SELECT FROM pg_constraint WHERE conrelid = 'app_users'::regclass
               AND conname = 'app_users_role_check') THEN
        ALTER TABLE app_users DROP CONSTRAINT app_users_role_check, ALTER COLUMN role DROP NOT NULL;
        UPDATE app_users SET role = NULL WHERE role = 'viewer';
        ALTER TABLE app_users ADD CONSTRAINT account_role
            CHECK (role IN ('player', 'registrar', 'moderator', 'admin'));
    END IF;

    CREATE TABLE IF NOT EXISTS games (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        status text NOT NULL CHECK (status IN ('waiting', 'active', 'finished')),
        board text NOT NULL CHECK (char_length(board) = 64),
        current_turn text NOT NULL CHECK (current_turn IN ('white', 'black')),
        winner text CHECK (winner IN ('white', 'black')),
        version integer NOT NULL DEFAULT 1,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    );

    CREATE TABLE IF NOT EXISTS game_players (
        game_id uuid NOT NULL REFERENCES games (id) ON DELETE CASCADE,
        side text NOT NULL CHECK (side IN ('white', 'black')),
        token_hash text NOT NULL,
        PRIMARY KEY (game_id, side)
    );

    CREATE TABLE IF NOT EXISTS game_messages (
        id bigserial PRIMARY KEY,
        game_id uuid NOT NULL REFERENCES games (id) ON DELETE CASCADE,
        username text REFERENCES app_users(username),
        type text NOT NULL DEFAULT 'player',
        text text NOT NULL CHECK (char_length(text) > 0),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        CHECK ((type = 'player' AND username IS NOT NULL AND char_length(text) <= 300)
            OR (type = 'system' AND username IS NULL))
    );
    CREATE INDEX IF NOT EXISTS game_messages_history ON game_messages (game_id, id);

    CREATE TABLE IF NOT EXISTS moves (
        id bigserial PRIMARY KEY,
        game_id uuid NOT NULL REFERENCES games (id) ON DELETE CASCADE,
        move_no integer NOT NULL,
        player_side text NOT NULL CHECK (player_side IN ('white', 'black')),
        from_cell integer NOT NULL CHECK (from_cell BETWEEN 0 AND 63),
        to_cell integer NOT NULL CHECK (to_cell BETWEEN 0 AND 63),
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (game_id, move_no)
    );

    CREATE TABLE IF NOT EXISTS outbox_events (
        sequence bigserial PRIMARY KEY,
        event_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
        game_id uuid NOT NULL,
        type text NOT NULL,
        request_id text NOT NULL,
        data jsonb NOT NULL DEFAULT '{}',
        created_at timestamptz NOT NULL DEFAULT now()
    );

    -- Older games have no account information. Keep their side tokens valid.
    ALTER TABLE game_players ADD COLUMN IF NOT EXISTS username text REFERENCES app_users(username);
    CREATE INDEX IF NOT EXISTS game_players_username ON game_players (username);

    CREATE TABLE IF NOT EXISTS user_bans (
        id bigserial PRIMARY KEY,
        username text NOT NULL REFERENCES app_users(username),
        issued_by text NOT NULL REFERENCES app_users(username),
        game_id uuid REFERENCES games(id) ON DELETE SET NULL,
        reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 300),
        created_at timestamptz NOT NULL DEFAULT now(),
        expires_at timestamptz DEFAULT now() + interval '720 hours',
        CHECK (expires_at > created_at)
    );
    CREATE INDEX IF NOT EXISTS user_bans_player ON user_bans (username, expires_at);
    ALTER TABLE user_bans
        ADD COLUMN IF NOT EXISTS reviewed_by text REFERENCES app_users(username),
        ADD COLUMN IF NOT EXISTS reviewed_at timestamptz,
        ADD COLUMN IF NOT EXISTS comment text,
        ADD COLUMN IF NOT EXISTS lifted_by text REFERENCES app_users(username),
        ADD COLUMN IF NOT EXISTS lifted_at timestamptz,
        ADD COLUMN IF NOT EXISTS lift_comment text;

    -- The original report, decision and early lift have separate authors and dates.
    CREATE OR REPLACE VIEW ban_history AS
        SELECT b.*, CASE
            WHEN lifted_at IS NOT NULL THEN 'lifted'
            WHEN expires_at <= statement_timestamp() THEN 'expired'
            WHEN reviewed_at IS NULL THEN 'pending'
            WHEN expires_at IS NULL THEN 'permanent'
            ELSE 'temporary'
        END AS status FROM user_bans b;

    CREATE OR REPLACE FUNCTION is_banned(player_name text) RETURNS boolean
    LANGUAGE sql VOLATILE AS $fn$
        SELECT EXISTS (
            SELECT FROM user_bans WHERE username = player_name AND lifted_at IS NULL
              AND (expires_at IS NULL OR expires_at > clock_timestamp())
        )
    $fn$;

    CREATE OR REPLACE FUNCTION review_ban(
        actor text, ban_id bigint, decision text, deadline timestamptz, note text
    ) RETURNS jsonb LANGUAGE plpgsql AS $fn$
    DECLARE
        ban user_bans%ROWTYPE;
    BEGIN
        PERFORM FROM app_users WHERE username = actor AND role = 'admin' FOR SHARE;
        IF NOT FOUND THEN
            RETURN jsonb_build_object('error', 'forbidden');
        END IF;

        SELECT * INTO ban FROM user_bans WHERE id = ban_id FOR UPDATE;
        IF NOT FOUND THEN
            RETURN jsonb_build_object('error', 'not_found');
        END IF;
        IF ban.lifted_at IS NOT NULL OR ban.expires_at <= clock_timestamp()
           OR (ban.reviewed_at IS NOT NULL AND decision <> 'lift') THEN
            RETURN jsonb_build_object('error', 'closed');
        END IF;

        IF decision = 'lift' THEN
            UPDATE user_bans SET lifted_by = actor, lifted_at = clock_timestamp(), lift_comment = note
                WHERE id = ban_id;
        ELSIF decision = 'permanent' OR (decision = 'temporary' AND deadline > clock_timestamp()) THEN
            UPDATE user_bans SET reviewed_by = actor, reviewed_at = clock_timestamp(),
                expires_at = deadline, comment = note WHERE id = ban_id;
        ELSE
            RETURN jsonb_build_object('error', 'deadline');
        END IF;
        RETURN (SELECT to_jsonb(h) FROM ban_history h WHERE h.id = ban_id);
    END;
    $fn$;

    -- Role changes lock the same account FOR UPDATE. A volatile function
    -- takes a fresh snapshot after waiting for a concurrent create or join.
    CREATE OR REPLACE FUNCTION has_open_game(player_name text) RETURNS boolean
    LANGUAGE sql VOLATILE AS $fn$
        SELECT EXISTS (
            SELECT FROM game_players p JOIN games g ON g.id = p.game_id
            WHERE p.username = player_name AND g.status <> 'finished'
        )
    $fn$;

    CREATE OR REPLACE FUNCTION can_enter_game(player_name text) RETURNS boolean
    LANGUAGE plpgsql AS $fn$
    BEGIN
        PERFORM FROM app_users WHERE username = player_name AND role = 'player' FOR SHARE;
        RETURN FOUND AND NOT is_banned(player_name);
    END;
    $fn$;

    ALTER TABLE games ADD COLUMN IF NOT EXISTS capture_from integer
        CHECK (capture_from BETWEEN 0 AND 63);
    ALTER TABLE games ADD COLUMN IF NOT EXISTS captured_cells jsonb NOT NULL DEFAULT '[]'
        CHECK (jsonb_typeof(captured_cells) = 'array');
    ALTER TABLE moves ADD COLUMN IF NOT EXISTS captured_cell integer
        CHECK (captured_cell BETWEEN 0 AND 63);
    ALTER TABLE moves ADD COLUMN IF NOT EXISTS promoted boolean NOT NULL DEFAULT false;
    ALTER TABLE games ADD COLUMN IF NOT EXISTS finish_reason text
        CHECK (finish_reason IS NULL OR (finish_reason = 'ban' AND status = 'finished'));

    -- One call, one transaction. Lock accounts before games, and games in UUID
    -- order so simultaneous bans of two opponents cannot lock them in reverse.
    DROP FUNCTION IF EXISTS issue_ban(text, text, uuid, text, text);
    CREATE OR REPLACE FUNCTION issue_ban(
        actor text, target text, source_game uuid, explanation text, correlation text,
        deadline timestamptz DEFAULT NULL
    ) RETURNS jsonb LANGUAGE plpgsql AS $fn$
    DECLARE
        ban user_bans%ROWTYPE;
        game games%ROWTYPE;
        square integer;
        victor text;
        notice text;
        closed uuid[] := '{}';
    BEGIN
        PERFORM FROM app_users WHERE username IN (actor, target)
            ORDER BY username FOR NO KEY UPDATE;
        IF NOT EXISTS (SELECT FROM app_users WHERE username = actor
                       AND (role = 'admin' OR (role = 'moderator' AND source_game IS NOT NULL))) THEN
            RETURN jsonb_build_object('error', 'forbidden');
        END IF;
        IF NOT EXISTS (SELECT FROM app_users WHERE username = target AND role = 'player')
           OR is_banned(target) THEN
            RETURN jsonb_build_object('error', 'unavailable');
        END IF;

        -- can_enter_game holds a share lock until create/join commits. After
        -- acquiring the account, this query sees all games won by that race.
        PERFORM FROM games g WHERE g.status <> 'finished'
            AND g.id IN (SELECT game_id FROM game_players WHERE username = target)
            ORDER BY g.id FOR UPDATE;
        IF source_game IS NOT NULL AND NOT EXISTS (
                       SELECT FROM games g JOIN game_players p ON p.game_id = g.id
                       WHERE g.id = source_game AND g.status = 'active' AND p.username = target) THEN
            RETURN jsonb_build_object('error', 'inactive');
        END IF;

        ban.created_at := clock_timestamp();
        IF source_game IS NOT NULL THEN
            deadline := ban.created_at + interval '720 hours';
            notice := 'до разбирательства';
        ELSE
            IF deadline <= ban.created_at THEN
                RETURN jsonb_build_object('error', 'deadline');
            END IF;
            ban.reviewed_by := actor;
            ban.reviewed_at := ban.created_at;
            notice := CASE WHEN deadline IS NULL THEN 'бессрочно'
                ELSE 'до ' || to_char(deadline AT TIME ZONE 'UTC', 'DD.MM.YYYY HH24:MI:SS') || ' UTC' END;
        END IF;
        INSERT INTO user_bans (username, issued_by, game_id, reason, created_at, expires_at,
                               reviewed_by, reviewed_at)
            VALUES (target, actor, source_game, explanation, ban.created_at, deadline,
                    ban.reviewed_by, ban.reviewed_at) RETURNING * INTO ban;
        notice := format('Игрок %s заблокирован %s. Причина — %s', target, notice, explanation);
        FOR game IN
            SELECT * FROM games WHERE status <> 'finished'
              AND id IN (SELECT game_id FROM game_players WHERE username = target)
        LOOP
            -- Waiting games and self-play have no opponent to award a win to.
            SELECT side INTO victor FROM game_players
                WHERE game_id = game.id AND username IS DISTINCT FROM target
                  AND game.status = 'active';
            FOR square IN SELECT jsonb_array_elements_text(game.captured_cells) LOOP
                game.board := overlay(game.board placing '.' from square + 1 for 1);
            END LOOP;
            UPDATE games SET status = 'finished', winner = victor, finish_reason = 'ban',
                board = game.board, capture_from = NULL, captured_cells = '[]',
                version = version + 1, updated_at = now() WHERE id = game.id;
            INSERT INTO game_messages (game_id, type, text)
                VALUES (game.id, 'system', notice || E'\n' || CASE victor
                    WHEN 'white' THEN 'Чёрным засчитано техническое поражение.'
                    WHEN 'black' THEN 'Белым засчитано техническое поражение.'
                    ELSE 'Партия закрыта без результата.' END);
            INSERT INTO outbox_events (game_id, type, request_id, data)
                VALUES (game.id, 'game.finished', correlation,
                        jsonb_build_object('winner', victor, 'version', game.version + 1, 'finish_reason', 'ban'));
            closed := array_append(closed, game.id);
        END LOOP;
        RETURN (SELECT to_jsonb(h) FROM ban_history h WHERE h.id = ban.id)
               || jsonb_build_object('closed', closed);
    END;
    $fn$;

    -- Upgrade games from the earlier one-step rules: crown only men already
    -- on their own promotion rank, not the opposing men starting there.
    UPDATE games
    SET board = regexp_replace(substr(board, 1, 8), 'w', 'W', 'g')
                || substr(board, 9, 48)
                || regexp_replace(substr(board, 57, 8), 'b', 'B', 'g'),
        version = version + 1,
        updated_at = now()
    WHERE substr(board, 1, 8) LIKE '%w%' OR substr(board, 57, 8) LIKE '%b%';
END;
$schema$;
