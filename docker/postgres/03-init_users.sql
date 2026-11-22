-- Logins for the Chainlit app: the 5 employees of team T07 (IT Support).
-- Runs once, when the Postgres volume is empty (like 02-init_tickets.sql).
-- Only bcrypt hashes are stored, never passwords.
-- To change a password: make a new hash with
--   docker compose exec app python -m helpdesk_lite.auth.hash_password
-- and replace it below.

CREATE TABLE IF NOT EXISTS users (
    employee_id   TEXT        PRIMARY KEY,
    username      TEXT        NOT NULL UNIQUE,
    password_hash TEXT        NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- usernames must be lowercase: the login lowercases what the user types.
INSERT INTO users (employee_id, username, password_hash) VALUES
    ('E033', 'yannis', '$2b$12$yXynJVfua18lHTfOCc2SMeDD7Z6Q7E1Yek7d9kh3gt3Yj46tZEO2.'),  -- Yannis Sotiriou
    ('E034', 'marcus', '$2b$12$O99fbG8i18vB3mAb6iyJkOlb57PjawKZWeFK.YDi8e/.gBn8l2pee'),  -- Marcus Webb
    ('E035', 'dora', '$2b$12$DeEHGw8fKCYt1Um2hN7eo.IRwkk3RSFXwT3btf2f.dQru2XhERSCm'),  -- Dora Evangelou
    ('E036', 'ben', '$2b$12$CJg8RQhYFMtUPBySJFDXQ.VyRz54ix9t7QeiUrEseQrfSaM/1qKC2'),  -- Ben Takahashi
    ('E037', 'lena', '$2b$12$DfgmB77iteOxq2hDcJUcyOiyZY1CLqkpeO4Y10F68EzIWq9Kzrqiu')  -- Lena Fotiou
ON CONFLICT (employee_id) DO NOTHING;
