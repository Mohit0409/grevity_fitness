# Gravity F09 ADMS controlled cutover

This runbook replaces EasyGymFit's ADMS role only during an explicitly approved maintenance window. It is not a daytime procedure.

## Current safety boundary

- EasyGymFit remains authoritative while the gym is open.
- Gravity must send zero commands to the live F09 until the controlled outbound step is approved.
- The live F09 is serial `NYU7251400254` at `192.168.1.201`.
- EasyGymFit currently provides the device service on TCP 8088; web is 8098 and its PostgreSQL is local 5442.
- Historical F09 ADMS target information must not be trusted for rollback. Record the exact current server address and port from the device immediately before changing it.
- Never reset or guess the F09 communication key.
- Never delete a device user, fingerprint, face template, biodata, biophoto, or attendance log during migration.

## Gravity fail-closed configuration

Normal production configuration keeps the listener/outbound controls off and no real user ID armed:

```text
GRAVITY_BIOMETRIC_ADMS_ENABLED=false
GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED=false
GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS=
```

A LAN listener is rejected in production unless `GRAVITY_BIOMETRIC_ADMS_ALLOWED_IPS` is set. Real outbound is rejected unless the ADMS listener is enabled, exactly one F09 serial is allowlisted, and exactly one F09 user ID is allowlisted for the controlled member test. For Stage 2 that serial must be `NYU7251400254`.

## Before the maintenance window

1. Do not change the F09 while members are entering the gym.
2. Confirm EasyGymFit is healthy on 8088/8098 and PostgreSQL is healthy on 5442.
3. Create a verified Gravity backup and run the recovery drill.
4. Record the deployed Gravity Git SHA and keep the previous known-good checkout available.
5. Confirm Gravity has the F09 device record with the exact serial and member-to-F09 ID mappings.
6. Confirm there are no unexplained open real-device access commands.
7. On the F09, photograph/write down the exact current ADMS server address and port. This is the rollback value.
8. Do not uninstall, stop, reconfigure, or upgrade EasyGymFit.

## Stage 1: inbound-only Gravity test

After the gym is closed, configure Gravity's protected environment for the listener while keeping outbound disabled:

```text
GRAVITY_BIOMETRIC_ADMS_ENABLED=true
GRAVITY_BIOMETRIC_ADMS_HOST=0.0.0.0
GRAVITY_BIOMETRIC_ADMS_PORT=8088
GRAVITY_BIOMETRIC_ADMS_ALLOWED_IPS=192.168.1.201
GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED=false
GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_SERIALS=
GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS=
```

Restart Gravity and run the network audit. The Admin web server must remain loopback-only; only the ADMS listener is LAN-facing and it accepts requests only from the F09 source IP.

Change only the F09 ADMS server destination to the Gravity host/port recorded for the test. Do not change IP, subnet, gateway, users, biometrics, time, or door settings.

Pass conditions for Stage 1:

- F09 registers/heartbeats with Gravity.
- `/iclock/getrequest` returns `OK` because real outbound is disabled.
- A normal already-enrolled fingerprint scan arrives as `verifytype=1`.
- A normal already-enrolled face scan arrives as `verifytype=15`.
- System events such as `pin=0`, `event=202`, `verifytype=200` are ignored as attendance.
- Attendance appears against the mapped Gravity member without duplicate events.

Any failure means rollback immediately; do not arm outbound.

## Stage 2: one controlled outbound test

Only after Stage 1 passes, arm exactly the known F09 serial and exactly one selected member's F09 user ID:

```text
GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED=true
GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_SERIALS=NYU7251400254
GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS=<SELECTED_F09_USER_ID>
```

Restart Gravity, verify the displayed state says real outbound is ARMED, and perform one controlled member access change. Expected commands are limited to `DATA UPDATE user`, `DATA UPDATE userauthorize`, or `DATA DELETE userauthorize`. Gravity has no encoder for biometric templates, face images, `ENROLL_BIO`, or `DATA DELETE user`.

Pass conditions for Stage 2:

- command state moves `pending -> delivered -> acknowledged` and F09 returns `Return=0` for every delivered wire command;
- an acknowledgement is not treated as physical confirmation for a real F09;
- the selected member is then physically tested and can enter when authorized;
- disabling access removes only `userauthorize` and leaves the enrolled user/biometrics intact;
- the same member is physically checked after disable and the expected access restriction is observed;
- no unrelated F09 user changes occur.

## Stage 2 one-member execution worksheet

Do not begin this worksheet until the separate Stage 1 chat has explicitly reported `STAGE 1 PASS`. If the selected member/PIN is not already recorded, stop and ask for it before arming outbound.

Record these values before arming anything:

- Stage 1 result/evidence: `STAGE 1 PASS` / ______
- Deployed Gravity Git SHA: ______
- F09 serial observed by Gravity: `NYU7251400254`
- Selected member: ______
- Selected F09 user ID/PIN: ______
- Selected member's pre-test physical access state (allowed/denied): ______
- Pre-Stage-1 EasyGymFit ADMS rollback server address: ______
- Pre-Stage-1 EasyGymFit ADMS rollback port: ______
- Rollback capture evidence (photo/screenshot + timestamp): ______
- EasyGymFit health before Stage 2: TCP 8088 ______ / web 8098 ______ / PostgreSQL 5442 ______
- Unexplained pending/delivered real-device commands: must be `0`

The EasyGymFit rollback address/port must come from the value captured from the F09 before Stage 1 changed its ADMS destination. Do not infer it from historical notes such as `192.168.1.8:8088`, and do not substitute Gravity's current Stage-1 target. If that rollback value was not captured, Stage 2 is blocked.

Arm only this exact tuple:

```text
GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED=true
GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_SERIALS=NYU7251400254
GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS=<SELECTED_F09_USER_ID>
```

After restart, status must show real outbound `ARMED` with exactly `targets=1`. If the serial or PIN differs, or target count is not 1, set outbound false and stop.

Controlled sequence:

1. Refresh/reconcile access only for the selected F09 device/member. Confirm no command exists for any other PIN.
2. Enable/authorize the selected PIN. Expected wire output is limited to `DATA UPDATE user` followed by `DATA UPDATE userauthorize` for that same PIN.
3. For every delivered wire command, require the F09 acknowledgement `Return=0`. Gravity may then show `acknowledged`; this proves protocol acknowledgement only, not physical door access.
4. Physically test the selected person at the door and record whether entry succeeds. This observation is the physical proof.
5. Disable only the selected PIN's door authorization. Expected wire output is only `DATA DELETE userauthorize Pin=<SELECTED_F09_USER_ID>`. No `DATA DELETE user`, biometric-template, face-image, biodata, biophoto, or `ENROLL_BIO` command is permitted.
6. Require `Return=0`, then physically test again and record the expected denial/restriction. Confirm the F09 user, fingerprint and face remain enrolled.
7. Restore the selected PIN to its recorded pre-test access state before handoff. If the pre-test state was allowed, re-authorize only this same PIN and require `Return=0` plus a final physical access check. If the pre-test state was denied, leave it denied.
8. Set `GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED=false` immediately after the selected PIN is back at its pre-test state. Restart Gravity and confirm real outbound is disabled.
9. Do not broaden the serial/PIN allowlists, do not synchronize other users, and do not uninstall or stop EasyGymFit. Hand the evidence back for parallel-run/full-sync planning.

At every point, any command for another PIN, any nonzero return, any unexpected command type, or any mismatch between protocol ACK and observed door behavior is a Stage 2 failure and triggers immediate rollback.

## Immediate rollback

If any pass condition fails:

1. Set `GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED=false` first.
2. Change only the F09 ADMS destination back to the exact address/port recorded before Stage 1.
3. Confirm EasyGymFit again shows the F09 online and receives a normal scan.
4. Confirm EasyGymFit 8088/8098 and PostgreSQL 5442 remain healthy.
5. Leave Gravity's failed/pending command audit intact for diagnosis; do not delete rows manually.
6. Do not delete or recreate F09 users in an attempt to repair synchronization.
7. Keep EasyGymFit installed and preserve the verified Gravity backup.

## Final migration rule

EasyGymFit is removed only after a separate validation period proves startup recovery, attendance, membership renewal/expiry, access disable/enable, offline retry, reboot recovery, and rollback. A successful single-device test is not permission to uninstall the existing software.
