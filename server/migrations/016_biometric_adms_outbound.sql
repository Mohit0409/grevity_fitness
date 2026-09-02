-- Persist per-wire acknowledgement state for simulator-validated ADMS delivery.
ALTER TABLE biometric_access_commands
    ADD COLUMN wire_expected_ids_json TEXT NOT NULL DEFAULT '[]';

ALTER TABLE biometric_access_commands
    ADD COLUMN wire_acked_ids_json TEXT NOT NULL DEFAULT '[]';

UPDATE app_metadata
SET value = 'biometric_adms_outbound_v1',
    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
WHERE key = 'schema_stage';
