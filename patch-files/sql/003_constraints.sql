DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'app_users_telegram_user_id_unique'
    ) THEN
        ALTER TABLE app_users
            ADD CONSTRAINT app_users_telegram_user_id_unique UNIQUE (telegram_user_id);
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'candidate_profiles_user_id_unique'
    ) THEN
        ALTER TABLE candidate_profiles
            ADD CONSTRAINT candidate_profiles_user_id_unique UNIQUE (user_id);
    END IF;
END $$;
