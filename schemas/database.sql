-- Users table (Discord users who have logged in)
CREATE TABLE IF NOT EXISTS users (
  id VARCHAR(32) PRIMARY KEY, -- Discord snowflake ID
  username VARCHAR(100) NOT NULL,
  avatar VARCHAR(255),
  is_admin BOOLEAN DEFAULT FALSE,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  updated_at TIMESTAMPTZ DEFAULT NOW(),
  last_activity_view TIMESTAMPTZ DEFAULT NOW()
);

-- Admin owners table (bot owners who have admin access)
-- These are synced from your Discord bot
CREATE TABLE IF NOT EXISTS admin_owners (
  discord_id VARCHAR(32) PRIMARY KEY,
  username VARCHAR(100) NOT NULL,
  added_at TIMESTAMPTZ DEFAULT NOW(),
  added_by VARCHAR(32)
);

-- Sessions table for auth
CREATE TABLE IF NOT EXISTS sessions (
  id VARCHAR(64) PRIMARY KEY,
  user_id VARCHAR(32) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  access_token TEXT NOT NULL,
  refresh_token TEXT,
  expires_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Tickets table
CREATE TABLE IF NOT EXISTS tickets (
  id VARCHAR(64) PRIMARY KEY,
  channel_name VARCHAR(100) NOT NULL,
  user_id VARCHAR(32) NOT NULL,
  user_name VARCHAR(100) NOT NULL,
  closed_by VARCHAR(100) NOT NULL,
  message_count INTEGER DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL,
  closed_at TIMESTAMPTZ NOT NULL
);

-- Numbers of new tickets. Older versions counted the stored tickets instead,
-- so this catches up with them and skips the number an open ticket may have.
-- Deleted tickets are missing from the count, so the first time the highest
-- number in a channel name counts too. Later a renamed channel changes nothing.
CREATE SEQUENCE IF NOT EXISTS ticket_numbers;
SELECT setval('ticket_numbers', stored.number + 1)
FROM ticket_numbers AS taken
CROSS JOIN LATERAL (
  SELECT GREATEST(
    COUNT(*),
    MAX(substring(channel_name FROM '-([0-9]{4})$')::INTEGER)
      FILTER (WHERE NOT taken.is_called)
  ) AS number
  FROM tickets
) AS stored
WHERE stored.number >= CASE WHEN taken.is_called THEN taken.last_value ELSE 1 END;

-- Ticket messages table
CREATE TABLE IF NOT EXISTS ticket_messages (
  id VARCHAR(64) PRIMARY KEY,
  ticket_id VARCHAR(64) NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
  content TEXT NOT NULL,
  author_id VARCHAR(32) NOT NULL,
  author_name VARCHAR(100) NOT NULL,
  is_staff BOOLEAN DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL
);

-- Data Deletion Requests Table
-- IMPORTANT: No CASCADE on user_id - records preserved for audit trail after user deletion
CREATE TABLE IF NOT EXISTS deletion_requests (
  id SERIAL PRIMARY KEY,
  user_id VARCHAR(255) NOT NULL, -- No FK constraint to prevent CASCADE deletion
  requested_at TIMESTAMPTZ DEFAULT NOW(),
  status VARCHAR(50) DEFAULT 'pending', -- pending, approved, denied
  reviewed_by VARCHAR(255),
  reviewed_at TIMESTAMPTZ,
  reason TEXT, -- User's reason for deletion
  admin_reason TEXT, -- Admin's reason for approval/denial
  deleted_username VARCHAR(100) -- Store username before deletion for audit trail
);

-- Activity Logs Table for Admin Actions
-- Tracks all admin activity with profile pictures and timestamps
CREATE TABLE IF NOT EXISTS activity_logs (
  id SERIAL PRIMARY KEY,
  admin_id VARCHAR(32) NOT NULL, -- Discord user ID of admin who performed action
  admin_username VARCHAR(100) NOT NULL, -- Username at time of action
  admin_avatar VARCHAR(255), -- Profile picture URL from Discord
  action_type VARCHAR(50) NOT NULL, -- Type of action (deletion_approved, ticket_viewed, etc.)
  action_details TEXT, -- JSON string with additional details
  target_user_id VARCHAR(32), -- User ID affected by the action (if applicable)
  target_username VARCHAR(100), -- Username of affected user
  ip_address VARCHAR(45), -- IP address of admin (optional, for security)
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================
-- INDEXES FOR PERFORMANCE
-- ============================================

-- Ticket indexes
CREATE INDEX IF NOT EXISTS idx_tickets_user_id ON tickets(user_id);
CREATE INDEX IF NOT EXISTS idx_tickets_closed_at ON tickets(closed_at DESC);
CREATE INDEX IF NOT EXISTS idx_ticket_messages_ticket_id ON ticket_messages(ticket_id);

-- Session indexes
CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at);

-- Deletion request indexes
CREATE INDEX IF NOT EXISTS idx_deletion_requests_user_id ON deletion_requests(user_id);
CREATE INDEX IF NOT EXISTS idx_deletion_requests_status ON deletion_requests(status);

-- Activity log indexes
CREATE INDEX IF NOT EXISTS idx_activity_logs_admin_id ON activity_logs(admin_id);
CREATE INDEX IF NOT EXISTS idx_activity_logs_action_type ON activity_logs(action_type);
CREATE INDEX IF NOT EXISTS idx_activity_logs_created_at ON activity_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_activity_logs_target_user_id ON activity_logs(target_user_id);

-- Simple index for recent activity lookups (removed WHERE clause with NOW())
CREATE INDEX IF NOT EXISTS idx_activity_logs_admin_recent ON activity_logs(admin_id, created_at DESC);

-- ============================================
-- FUNCTIONS AND TRIGGERS
-- ============================================

-- Function to update updated_at timestamp
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
  NEW.updated_at = NOW();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Trigger to auto-update updated_at on users table
DROP TRIGGER IF EXISTS update_users_updated_at ON users;
CREATE TRIGGER update_users_updated_at
  BEFORE UPDATE ON users
  FOR EACH ROW
  EXECUTE FUNCTION update_updated_at_column();
