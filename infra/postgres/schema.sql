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

    CREATE OR REPLACE FUNCTION is_banned(player_name text) RETURNS boolean
    LANGUAGE sql VOLATILE AS $fn$
        SELECT EXISTS (
            SELECT FROM user_bans WHERE username = player_name
              AND (expires_at IS NULL OR expires_at > clock_timestamp())
        )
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
