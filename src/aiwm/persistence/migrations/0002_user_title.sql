-- 0002: a user-chosen session name that Claude's own session_title updates never overwrite.
ALTER TABLE conversations ADD COLUMN user_title TEXT;
CREATE INDEX ix_conv_activity ON conversations(last_activity_at);
