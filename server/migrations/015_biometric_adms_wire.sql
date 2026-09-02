-- Preserve membership start dates for F09 ADMS access-window commands.
ALTER TABLE biometric_access_desired
ADD COLUMN valid_from INTEGER;

UPDATE app_metadata
SET value = 'biometric_adms_wire_v1',
    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
WHERE key = 'schema_stage';
