-- NGO Donation and Volunteer Management System
-- Module 1 (Increment 1): Database and User Authentication
-- Works on MySQL 5.7+, MySQL 8 and MariaDB 10.x

CREATE DATABASE IF NOT EXISTS ngo_donation_db
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE ngo_donation_db;

-- One table for every person who can log in.
-- Roles follow the approved PPT: Donor, Volunteer, Campaign Admin, Platform Admin.
CREATE TABLE IF NOT EXISTS users (
  user_id       INT UNSIGNED NOT NULL AUTO_INCREMENT,
  full_name     VARCHAR(100) NOT NULL,
  email         VARCHAR(120) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,            -- salted hash, never the real password
  role          ENUM('donor','volunteer','campaign_admin','platform_admin')
                NOT NULL DEFAULT 'donor',
  is_active     TINYINT(1)   NOT NULL DEFAULT 1,
  phone         VARCHAR(20)  NULL,
  city          VARCHAR(80)  NULL,
  photo_filename VARCHAR(64) NULL,
  created_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id),
  UNIQUE KEY uq_users_email (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Module 2 (Increment 2): Campaign Management
CREATE TABLE IF NOT EXISTS campaigns (
  campaign_id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  title       VARCHAR(120) NOT NULL,
  description TEXT         NOT NULL,
  category    ENUM('education','food','health','shelter','other') NOT NULL DEFAULT 'other',
  goal_amount DECIMAL(12,2) NOT NULL,
  status      ENUM('active','closed') NOT NULL DEFAULT 'active',
  image_filename VARCHAR(64) NULL,                -- optional photo or logo of the campaign
  location    VARCHAR(200) NULL,                  -- where the work happens (address or place)
  city        VARCHAR(80)  NULL,                  -- used to find volunteers near the campaign
  contact_name  VARCHAR(80) NULL,                 -- who volunteers should contact
  contact_phone VARCHAR(20) NULL,
  registration_no VARCHAR(60) NULL,               -- NGO / trust registration number, checked by the platform admin
  approval_status ENUM('pending','approved','rejected') NOT NULL DEFAULT 'approved',
  review_note VARCHAR(255) NULL,                  -- reason given when a campaign or an edit is rejected
  pending_edit MEDIUMTEXT NULL,                   -- JSON: edits of a live campaign, applied only after the platform admin approves
  closed_reason VARCHAR(255) NULL,                -- reason when the platform admin closed the campaign
  reviewed_by INT UNSIGNED NULL,
  reviewed_at DATETIME NULL,
  created_by  INT UNSIGNED NOT NULL,              -- the campaign admin who created it
  created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (campaign_id),
  KEY idx_campaigns_status (status),
  CONSTRAINT fk_campaigns_user FOREIGN KEY (created_by) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Module 3 (Increment 3): Donation Management
-- Donations are SIMULATED test transactions. No real payment gateway is used.
CREATE TABLE IF NOT EXISTS donations (
  donation_id     INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  campaign_id     INT UNSIGNED  NOT NULL,
  donor_id        INT UNSIGNED  NOT NULL,
  amount          DECIMAL(12,2) NOT NULL,
  transaction_ref VARCHAR(20)   NOT NULL,          -- test reference such as TEST-1A2B3C4D5E
  created_at      TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (donation_id),
  UNIQUE KEY uq_donations_ref (transaction_ref),
  KEY idx_donations_campaign (campaign_id),
  KEY idx_donations_donor (donor_id),
  CONSTRAINT fk_donations_campaign FOREIGN KEY (campaign_id) REFERENCES campaigns (campaign_id),
  CONSTRAINT fk_donations_donor FOREIGN KEY (donor_id) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Module 4 (Increment 4): Volunteer Management
CREATE TABLE IF NOT EXISTS tasks (
  task_id     INT UNSIGNED NOT NULL AUTO_INCREMENT,
  campaign_id INT UNSIGNED NOT NULL,
  title       VARCHAR(120) NOT NULL,
  description TEXT         NOT NULL,
  due_date    DATE         NULL,
  location    VARCHAR(200) NULL,                   -- where this task happens (used to show tasks near the volunteer)
  assigned_to INT UNSIGNED NULL,                   -- the volunteer (empty = open for volunteers to choose)
  interest    ENUM('offered','interested') NOT NULL DEFAULT 'offered',  -- the volunteer must say Interested before starting
  status      ENUM('pending','in_progress','completed') NOT NULL DEFAULT 'pending',
  proof_image VARCHAR(64) NULL,                    -- photo the volunteer uploads when completing the task
  completed_at DATETIME    NULL,
  certificate_no VARCHAR(24) NULL,                 -- number printed on the PDF certificate
  created_by  INT UNSIGNED NOT NULL,               -- the admin who created it
  created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (task_id),
  KEY idx_tasks_assigned (assigned_to),
  KEY idx_tasks_campaign (campaign_id),
  CONSTRAINT fk_tasks_campaign FOREIGN KEY (campaign_id) REFERENCES campaigns (campaign_id),
  CONSTRAINT fk_tasks_volunteer FOREIGN KEY (assigned_to) REFERENCES users (user_id),
  CONSTRAINT fk_tasks_creator FOREIGN KEY (created_by) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- A volunteer who says "Not interested" in an open task no longer sees it
CREATE TABLE IF NOT EXISTS task_declines (
  task_id    INT UNSIGNED NOT NULL,
  user_id    INT UNSIGNED NOT NULL,
  created_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (task_id, user_id),
  CONSTRAINT fk_declines_task FOREIGN KEY (task_id) REFERENCES tasks (task_id) ON DELETE CASCADE,
  CONSTRAINT fk_declines_user FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Extra: impact updates (where donations helped) with photo proof
CREATE TABLE IF NOT EXISTS campaign_updates (
  update_id   INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  campaign_id INT UNSIGNED  NOT NULL,
  title       VARCHAR(120)  NOT NULL,
  description TEXT          NOT NULL,
  amount_used DECIMAL(12,2) NULL,                  -- optional: how much was spent on this
  created_by  INT UNSIGNED  NOT NULL,
  created_at  TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (update_id),
  KEY idx_updates_campaign (campaign_id),
  CONSTRAINT fk_updates_campaign FOREIGN KEY (campaign_id) REFERENCES campaigns (campaign_id),
  CONSTRAINT fk_updates_creator FOREIGN KEY (created_by) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS update_images (
  image_id  INT UNSIGNED NOT NULL AUTO_INCREMENT,
  update_id INT UNSIGNED NOT NULL,
  filename  VARCHAR(64)  NOT NULL,                 -- random name of the stored photo
  PRIMARY KEY (image_id),
  UNIQUE KEY uq_update_images_file (filename),
  KEY idx_update_images_update (update_id),
  CONSTRAINT fk_update_images_update FOREIGN KEY (update_id) REFERENCES campaign_updates (update_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- One row per email attempt for an update (sent, saved to the outbox folder, or failed)
CREATE TABLE IF NOT EXISTS email_log (
  log_id     INT UNSIGNED NOT NULL AUTO_INCREMENT,
  update_id  INT UNSIGNED NULL,
  task_id    INT UNSIGNED NULL,
  kind       ENUM('update','task','otp') NOT NULL DEFAULT 'update',
  user_id    INT UNSIGNED NOT NULL,
  status     ENUM('sent','saved','failed') NOT NULL,
  error      VARCHAR(255) NULL,
  created_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (log_id),
  KEY idx_email_log_update (update_id),
  KEY idx_email_log_task (task_id),
  CONSTRAINT fk_email_log_update FOREIGN KEY (update_id) REFERENCES campaign_updates (update_id),
  CONSTRAINT fk_email_log_task FOREIGN KEY (task_id) REFERENCES tasks (task_id),
  CONSTRAINT fk_email_log_user FOREIGN KEY (user_id) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Forgot password: one-time codes sent by email (only a hash of the code is stored)
CREATE TABLE IF NOT EXISTS password_resets (
  reset_id   INT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id    INT UNSIGNED NOT NULL,
  otp_hash   CHAR(64)     NOT NULL,
  expires_at DATETIME     NOT NULL,
  attempts   TINYINT UNSIGNED NOT NULL DEFAULT 0,
  used       TINYINT(1)   NOT NULL DEFAULT 0,
  created_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (reset_id),
  KEY idx_resets_user (user_id),
  CONSTRAINT fk_resets_user FOREIGN KEY (user_id) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
