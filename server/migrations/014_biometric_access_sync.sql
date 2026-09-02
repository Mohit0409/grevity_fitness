-- Simulator-safe desired F09 access state and synchronization audit.
CREATE TABLE biometric_access_desired (
    device_id TEXT NOT NULL REFERENCES biometric_devices(id) ON DELETE CASCADE,
    person_id TEXT NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
    device_user_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK (enabled IN (0,1)),
    valid_until INTEGER,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (device_id, device_user_id)
);

CREATE INDEX idx_biometric_access_desired_person
    ON biometric_access_desired(person_id, device_id);

CREATE TABLE biometric_access_commands (
    id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL REFERENCES biometric_devices(id) ON DELETE CASCADE,
    device_serial TEXT NOT NULL,
    device_user_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('upsert_user','disable_user')),
    payload_json TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending','delivered','acked','failed','exhausted')),
    attempts INTEGER NOT NULL DEFAULT 0,
    return_code INTEGER,
    created_at INTEGER NOT NULL,
    delivered_at INTEGER,
    completed_at INTEGER
);
CREATE INDEX idx_biometric_access_commands_device_state
    ON biometric_access_commands(device_id, state, created_at);

CREATE TABLE biometric_access_sync_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL REFERENCES biometric_devices(id) ON DELETE CASCADE,
    person_id TEXT REFERENCES customers(id) ON DELETE SET NULL,
    device_user_id TEXT,
    command_id TEXT REFERENCES biometric_access_commands(id) ON DELETE SET NULL,
    stage TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL
);

CREATE INDEX idx_biometric_access_sync_audit_user
    ON biometric_access_sync_audit(device_id, device_user_id, id DESC);

UPDATE app_metadata
SET value = 'biometric_access_sync_v1',
    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
WHERE key = 'schema_stage';
