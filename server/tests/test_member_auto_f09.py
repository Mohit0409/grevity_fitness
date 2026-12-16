from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from server.gravity.admin import AdminService
from server.gravity.admin_software import AdminSoftwareService
from server.gravity.biometric import BiometricService, BiometricValidationError
from server.gravity.biometric_adms import GravityBiometricAdmsBridge, parse_adms_request
from server.gravity.config import Settings
from server.gravity.database import Database
from server.gravity.membership import MembershipService
from server.gravity.notification import NotificationService

ROOT=Path(__file__).resolve().parents[2]
SECRET='member-auto-f09-test-secret-key-long-enough'
class Clock:
 def __init__(self,v): self.value=v
 def __call__(self): return float(self.value)

class MemberAutoF09Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=TemporaryDirectory(); t=Path(self.tmp.name)
  self.settings=Settings.load(root_dir=ROOT,environ={'SECRET_KEY':SECRET,'GRAVITY_DATA_DIR':str(t/'data'),'GRAVITY_LOG_DIR':str(t/'logs'),'GRAVITY_BACKUP_DIR':str(t/'backups'),'APP_BASE_URL':'http://127.0.0.1:8787'})
  self.settings.ensure_directories(); self.db=Database(self.settings.database_path,self.settings.migrations_dir); self.db.migrate()
  self.clock=Clock(int(datetime(2026,9,6,18,0,tzinfo=timezone.utc).timestamp())); self.admin=AdminService(self.db,self.settings,clock=self.clock)
  with self.db.session() as c: c.execute("INSERT INTO admin_users(id,username,password_hash,role,status,encrypted_totp_secret,created_at,updated_at) VALUES ('admin-1','owner','x','owner','active','x',?,?)",(self.clock.value,self.clock.value))
  self.memberships=MembershipService(self.db,clock=self.clock); self.notifications=NotificationService(self.db,self.memberships,self.settings,clock=self.clock)
  for pid in ('plan-basic-monthly','plan-pro-monthly','plan-elite-monthly'): self.memberships.update_plan(pid,{'status':'active'},actor_admin_user_id='admin-1')
  self.software=AdminSoftwareService(self.db,self.memberships,self.admin,self.notifications,clock=self.clock); self.bio=BiometricService(self.db,self.settings,self.admin,clock=self.clock)
  self.device=self.bio.create_device({'name':'Sim F09','deviceIdentifier':'SIM-ENROLL','deviceSerial':'SIM-ENROLL','connectionMode':'adms','timezone':'Asia/Kolkata'},actor_admin_user_id='admin-1')['device']; self.bridge=GravityBiometricAdmsBridge(self.bio)
 def tearDown(self): self.tmp.cleanup()
 def member(self,suffix='10'):
  return self.software.create_customer_bundle({'displayName':'Auto Member '+suffix,'phone':'+9198765400'+suffix,'planId':'plan-basic-monthly','amountPaidPaise':0,'paymentMethod':'cash'},actor_admin_user_id='admin-1')['customer']
 def poll(self): return self.bridge.handle(parse_adms_request('GET',f"/iclock/getrequest?SN={self.device['deviceSerial']}"))
 def biodata_only(self,wire):
  text=next(line for line in wire.splitlines() if 'ENROLL_BIO' in line)
  fields={part.split('=',1)[0]:part.split('=',1)[1] for part in text.split(':',2)[2].replace('ENROLL_BIO ','').split('\t') if '=' in part}
  body=f"TYPE={fields['TYPE']}\tPIN={fields['PIN']}\tNO=0\tINDEX=0\tMAJOR_VER=58\tMINOR_VER=1\tTMP=SECRET_TEMPLATE\tBIOPHOTO=SECRET_PHOTO"
  return self.bridge.handle(parse_adms_request('POST',f"/iclock/cdata?SN={self.device['deviceSerial']}&type=BioData",body))
 def ack_only(self,wire,return_code=0):
  lines=[]
  for text in wire.splitlines():
   cid=int(text.split(':',2)[1]); verb='ENROLL_BIO' if 'ENROLL_BIO' in text else ('DATA DELETE' if 'DATA DELETE' in text else 'DATA UPDATE')
   lines.append(f'ID={cid}&Return={return_code}&CMD={verb}')
  return self.bridge.handle(parse_adms_request('POST',f"/iclock/devicecmd?SN={self.device['deviceSerial']}",'\n'.join(lines)))
 def ack(self,wire,return_code=0):
  if return_code==0 and any('ENROLL_BIO' in text for text in wire.splitlines()):
   self.assertEqual(self.biodata_only(wire),(200,'OK:1'))
  return self.ack_only(wire,return_code)
 def test_full_enrollment_is_pin_then_fingerprint_then_face_then_access(self):
  m=self.member('10'); started=self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1'); self.assertEqual(started['phase'],'creating_pin')
  status,wire=self.poll(); self.assertEqual(status,200); self.assertIn(':DATA UPDATE user ',wire); self.assertNotIn('userauthorize',wire)
  self.assertEqual(self.ack(wire),(200,'OK')); self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'enrolling_fingerprint')
  status,wire=self.poll(); self.assertEqual(status,200); self.assertIn('ENROLL_BIO TYPE=1',wire); self.assertIn('MODE=1',wire)
  self.assertEqual(self.ack(wire),(200,'OK')); self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'enrolling_face')
  status,wire=self.poll(); self.assertEqual(status,200); self.assertIn('ENROLL_BIO TYPE=9',wire); self.assertIn('MODE=1',wire)
  self.assertEqual(self.ack(wire),(200,'OK')); self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'enabling_access')
  status,wire=self.poll(); self.assertEqual(status,200); self.assertEqual(len(wire.splitlines()),2); self.assertIn('DATA UPDATE userauthorize',wire); self.assertNotIn('DATA DELETE user ',wire)
  self.assertEqual(self.ack(wire),(200,'OK')); self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'complete')
  with self.db.session() as c:
   all_text=' '.join(str(r[0]) for r in c.execute("SELECT detail_json FROM biometric_access_sync_audit").fetchall())+' '+ ' '.join(str(r[0]) for r in c.execute("SELECT payload_json FROM biometric_access_commands").fetchall())
   self.assertNotIn('SECRET_TEMPLATE',all_text); self.assertNotIn('SECRET_PHOTO',all_text)
   self.assertEqual(c.execute("SELECT enrolled_status FROM biometric_person_mappings WHERE person_id=?",(m['id'],)).fetchone()[0],'registered')

 def staff(self,suffix='20',status='active'):
  return self.software.create_customer_bundle({'personType':'staff','displayName':'Auto Staff '+suffix,'phone':'+9198765400'+suffix,'designation':'trainer','status':status,'joinedAt':self.clock.value-86400},actor_admin_user_id='admin-1')['customer']
 def test_staff_enrollment_reaches_door_access_without_a_membership(self):
  st=self.staff('20'); started=self.bio.start_enrollment(st['id'],enrollment_mode='both',actor_admin_user_id='admin-1'); self.assertEqual(started['phase'],'creating_pin')
  status,wire=self.poll(); self.assertEqual(status,200); self.assertIn(':DATA UPDATE user ',wire); self.assertNotIn('userauthorize',wire)
  self.assertEqual(self.ack(wire),(200,'OK')); status,wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=1',wire)
  self.assertEqual(self.ack(wire),(200,'OK')); status,wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=9',wire)
  self.assertEqual(self.ack(wire),(200,'OK')); self.assertEqual(self.bio.enrollment_status(st['id'])['phase'],'enabling_access')
  status,wire=self.poll(); self.assertIn('DATA UPDATE userauthorize',wire)
  self.assertEqual(self.ack(wire),(200,'OK')); self.assertEqual(self.bio.enrollment_status(st['id'])['phase'],'complete')
 def test_inactive_staff_cannot_be_given_door_access(self):
  st=self.staff('21',status='disabled'); self.bio.start_enrollment(st['id'],enrollment_mode='fingerprint',actor_admin_user_id='admin-1')
  status,wire=self.poll(); self.ack(wire); status,wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=1',wire)
  code,_=self.ack(wire); self.assertEqual(code,400)
  self.assertNotEqual(self.bio.enrollment_status(st['id'])['phase'],'complete'); self.assertEqual(self.poll(),(200,'OK'))
  self.assertNotEqual(self.bio.enrollment_status(st['id'])['phase'],'complete')
 def test_fingerprint_only_is_pin_then_fingerprint_then_access(self):
  m=self.member('41'); started=self.bio.start_enrollment(m['id'],enrollment_mode='fingerprint',actor_admin_user_id='admin-1')
  self.assertEqual((started['phase'],started['enrollmentMode']),('creating_pin','fingerprint'))
  _,wire=self.poll(); self.assertIn(':DATA UPDATE user ',wire); self.assertEqual(self.ack(wire),(200,'OK'))
  status=self.bio.enrollment_status(m['id']); self.assertEqual((status['phase'],status['enrollmentMode']),('enrolling_fingerprint','fingerprint'))
  _,finger=self.poll(); self.assertIn('ENROLL_BIO TYPE=1',finger); self.assertNotIn('TYPE=9',finger)
  self.assertEqual(self.ack(finger),(200,'OK')); self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'enabling_access')
  pin=self.bio.enrollment_status(m['id'])['deviceUserId']
  with self.db.session() as c:
   self.assertEqual(c.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE device_user_id=? AND payload_json LIKE '%remote_enroll_bio_type%:9%'",(pin,)).fetchone()[0],0)
   self.assertEqual(c.execute("SELECT enrolled_status FROM biometric_person_mappings WHERE person_id=?",(m['id'],)).fetchone()[0],'registered')
  _,access=self.poll(); self.assertIn('DATA UPDATE userauthorize',access); self.assertNotIn('ENROLL_BIO',access)
  self.assertEqual(self.ack(access),(200,'OK')); self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'complete')

 def test_selected_fingerprint_finger_is_sent_to_f09(self):
  m=self.member('43'); started=self.bio.start_enrollment(m['id'],enrollment_mode='fingerprint',finger_no=6,actor_admin_user_id='admin-1')
  self.assertEqual((started['phase'],started['enrollmentMode'],started['fingerNo']),('creating_pin','fingerprint',6))
  with self.assertRaises(BiometricValidationError): self.bio.start_enrollment(m['id'],enrollment_mode='fingerprint',finger_no=7,actor_admin_user_id='admin-1')
  _,wire=self.poll(); self.assertEqual(self.ack(wire),(200,'OK'))
  status=self.bio.enrollment_status(m['id']); self.assertEqual((status['phase'],status['fingerNo']),('enrolling_fingerprint',6))
  _,finger=self.poll(); self.assertIn('ENROLL_BIO TYPE=1',finger); self.assertIn('\tNO=6\t',finger)
  with self.assertRaises(BiometricValidationError):
   other=self.member('44'); self.bio.start_enrollment(other['id'],enrollment_mode='fingerprint',finger_no=10,actor_admin_user_id='admin-1')

 def test_face_only_is_pin_then_face_then_access(self):
  m=self.member('42'); started=self.bio.start_enrollment(m['id'],enrollment_mode='face',actor_admin_user_id='admin-1')
  self.assertEqual((started['phase'],started['enrollmentMode']),('creating_pin','face'))
  _,wire=self.poll(); self.assertIn(':DATA UPDATE user ',wire); self.assertEqual(self.ack(wire),(200,'OK'))
  status=self.bio.enrollment_status(m['id']); self.assertEqual((status['phase'],status['enrollmentMode']),('enrolling_face','face'))
  _,face=self.poll(); self.assertIn('ENROLL_BIO TYPE=9',face); self.assertNotIn('TYPE=1',face)
  self.assertEqual(self.ack(face),(200,'OK')); self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'enabling_access')
  pin=self.bio.enrollment_status(m['id'])['deviceUserId']
  with self.db.session() as c:
   self.assertEqual(c.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE device_user_id=? AND payload_json LIKE '%remote_enroll_bio_type%:1%'",(pin,)).fetchone()[0],0)
   self.assertEqual(c.execute("SELECT enrolled_status FROM biometric_person_mappings WHERE person_id=?",(m['id'],)).fetchone()[0],'registered')
  _,access=self.poll(); self.assertIn('DATA UPDATE userauthorize',access); self.assertNotIn('ENROLL_BIO',access)
  self.assertEqual(self.ack(access),(200,'OK')); self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'complete')

 def test_enroll_bio_accepts_ack_before_biodata_and_deduplicates_receipts(self):
  m=self.member('29'); self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1')
  _,wire=self.poll(); self.assertEqual(self.ack(wire),(200,'OK'))
  _,finger=self.poll(); self.assertIn('ENROLL_BIO TYPE=1',finger)
  real_f09=str(self.device['deviceSerial']) == 'NYU7251400254'
  if real_f09:
   other=self.member('30'); self._registered_mapping(other,'799',False)
  self.assertEqual(self.ack_only(finger),(200,'OK'))
  if real_f09:
   self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'enrolling_face')
  else:
   self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'enrolling_fingerprint')
   self.assertEqual(self.poll(),(200,'OK'))
   self.assertEqual(self.biodata_only(finger),(200,'OK:1'))
  self.assertEqual(self.biodata_only(finger),(200,'OK:1'))
  self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'enrolling_face')
  pin=self.bio.enrollment_status(m['id'])['deviceUserId']
  with self.db.session() as c:
   self.assertEqual(c.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE device_user_id=? AND payload_json LIKE '%remote_enroll_bio_type%:9%'",(pin,)).fetchone()[0],1)
  _,face=self.poll(); self.assertIn('ENROLL_BIO TYPE=9',face)
  self.assertEqual(self.ack_only(face),(200,'OK'))
  if real_f09:
   self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'enabling_access')
  else:
   self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'enrolling_face')
   self.assertEqual(self.poll(),(200,'OK'))
   self.assertEqual(self.biodata_only(face),(200,'OK:1'))
  self.assertEqual(self.biodata_only(face),(200,'OK:1'))
  self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'enabling_access')
  with self.db.session() as c:
   self.assertEqual(c.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE device_user_id=? AND payload_json LIKE '%\"enabled\":true%'",(pin,)).fetchone()[0],1)

 def test_failed_fingerprint_never_advances_to_face_or_access(self):
  m=self.member('26'); self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1'); _,wire=self.poll(); self.assertEqual(self.ack(wire),(200,'OK'))
  _,wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=1',wire); self.assertEqual(self.ack(wire,return_code=1),(200,'OK'))
  status=self.bio.enrollment_status(m['id']); self.assertEqual((status['phase'],status['failedStep']),('failed','fingerprint'))
  code,wire=self.poll(); self.assertEqual((code,wire),(200,'OK'))
  with self.db.session() as c:
   before_user_updates=c.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE device_user_id=? AND payload_json LIKE '%provision_only%'",(status['deviceUserId'],)).fetchone()[0]
   self.assertEqual(c.execute("SELECT COUNT(*) FROM biometric_access_desired WHERE person_id=?",(m['id'],)).fetchone()[0],0)
  retry=self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1'); self.assertEqual(retry['phase'],'enrolling_fingerprint')
  _,retry_wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=1',retry_wire); self.assertNotIn('DATA UPDATE user ',retry_wire)
  with self.db.session() as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE device_user_id=? AND payload_json LIKE '%provision_only%'",(status['deviceUserId'],)).fetchone()[0],before_user_updates)

 def test_failed_face_retry_does_not_repeat_fingerprint_or_pin_creation(self):
  m=self.member('31'); self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1')
  _,wire=self.poll(); self.assertEqual(self.ack(wire),(200,'OK'))
  _,wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=1',wire); self.assertEqual(self.ack(wire),(200,'OK'))
  _,wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=9',wire); self.assertEqual(self.ack(wire,return_code=1),(200,'OK'))
  status=self.bio.enrollment_status(m['id']); self.assertEqual((status['phase'],status['failedStep']),('failed','face'))
  retry=self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1'); self.assertEqual(retry['phase'],'enrolling_face')
  _,retry_wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=9',retry_wire); self.assertNotIn('ENROLL_BIO TYPE=1',retry_wire); self.assertNotIn('DATA UPDATE user ',retry_wire)

 def test_failed_access_keeps_biometrics_and_retries_only_authorization(self):
  m=self.member('27'); self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1')
  _,wire=self.poll(); self.assertEqual(self.ack(wire),(200,'OK'))
  _,wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=1',wire); self.assertEqual(self.ack(wire),(200,'OK'))
  _,wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=9',wire); self.assertEqual(self.ack(wire),(200,'OK'))
  _,wire=self.poll(); self.assertIn('DATA UPDATE userauthorize',wire); self.assertEqual(self.ack(wire,return_code=1),(200,'OK'))
  status=self.bio.enrollment_status(m['id']); self.assertEqual((status['phase'],status['failedStep']),('failed','access'))
  with self.db.session() as c: before=c.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE device_user_id=?",(status['deviceUserId'],)).fetchone()[0]
  retry=self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1'); self.assertEqual((retry['phase'],retry['failedStep']),('failed','access'))
  with self.db.session() as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE device_user_id=?",(status['deviceUserId'],)).fetchone()[0],before)

 def test_pin_allocator_never_reuses_historical_numeric_pin(self):
  m=self.member('11')
  with self.db.session() as c:
   c.execute("INSERT INTO biometric_device_users(id,device_id,device_user_id,display_name,enabled,synced_at) VALUES ('old-u',?,'507','Old',0,?)",(self.device['id'],self.clock.value))
   c.execute("INSERT INTO biometric_access_commands(id,device_id,device_serial,device_user_id,action,payload_json,state,created_at) VALUES ('old-c',?,?,'510','disable_user','{\"pin\":\"510\",\"enabled\":false}','acked',?)",(self.device['id'],self.device['deviceSerial'],self.clock.value)); c.commit()
  started=self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1'); self.assertEqual(started['deviceUserId'],'511')

 def test_complete_refuses_before_biometric_verification(self):
  m=self.member('12'); self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1'); _,wire=self.poll(); self.ack(wire)
  with self.assertRaises(BiometricValidationError): self.bio.complete_enrollment(m['id'],actor_admin_user_id='admin-1')

if __name__=='__main__': unittest.main()

class RealOperationalEnrollmentTests(MemberAutoF09Tests):
 def setUp(self):
  super().setUp()
  with self.db.session() as c:
   c.execute("DELETE FROM biometric_devices"); c.commit()
  from dataclasses import replace
  self.settings=replace(self.settings,biometric_adms_enabled=True,biometric_adms_operational_outbound_enabled=True)
  self.bio=BiometricService(self.db,self.settings,self.admin,clock=self.clock)
  self.device=self.bio.create_device({'name':'Real F09','deviceIdentifier':'1','deviceSerial':'NYU7251400254','connectionMode':'adms','timezone':'Asia/Kolkata'},actor_admin_user_id='admin-1')['device']
  with self.db.session() as c:
   c.execute("UPDATE biometric_devices SET status='online',last_seen_at=? WHERE id=?",(self.clock.value,self.device['id'])); c.commit()
  self.bridge=GravityBiometricAdmsBridge(self.bio)
 def test_real_operational_provision_is_one_pin_scoped_command(self):
  m=self.member('13'); status=self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1'); self.assertEqual(status['phase'],'creating_pin')
  code,wire=self.poll(); self.assertEqual(code,200); self.assertEqual(len(wire.splitlines()),1); self.assertIn('DATA UPDATE user ',wire); self.assertNotIn('userauthorize',wire)
  self.assertEqual(self.ack(wire),(200,'OK')); self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'enrolling_fingerprint')
 def test_real_operational_start_resumes_historical_acked_fingerprint_without_reenrolling(self):
  m=self.member('76'); self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1')
  _,wire=self.poll(); self.assertEqual(self.ack_only(wire),(200,'OK'))
  _,finger=self.poll(); self.assertIn('ENROLL_BIO TYPE=1',finger); self.assertEqual(self.ack_only(finger),(200,'OK'))
  pin=self.bio.enrollment_status(m['id'])['deviceUserId']
  with self.db.session() as c:
   face=c.execute("SELECT id FROM biometric_access_commands WHERE device_user_id=? AND payload_json LIKE '%remote_enroll_bio_type%:9%'",(pin,)).fetchone()
   self.assertIsNotNone(face); c.execute("DELETE FROM biometric_access_commands WHERE id=?",(face['id'],)); c.commit()
  self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'starting_face')
  resumed=self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1'); self.assertEqual(resumed['phase'],'enrolling_face')
  _,face_wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=9',face_wire); self.assertNotIn('TYPE=1',face_wire)

 def test_real_operational_historical_fingerprint_can_finish_without_face_or_reenrollment(self):
  m=self.member('77'); self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1')
  _,wire=self.poll(); self.assertEqual(self.ack_only(wire),(200,'OK'))
  _,finger=self.poll(); self.assertIn('ENROLL_BIO TYPE=1',finger); self.assertEqual(self.ack_only(finger),(200,'OK'))
  status=self.bio.enrollment_status(m['id']); pin=status['deviceUserId']
  with self.db.session() as c:
   face=c.execute("SELECT id FROM biometric_access_commands WHERE device_user_id=? AND payload_json LIKE '%remote_enroll_bio_type%:9%'",(pin,)).fetchone()
   self.assertIsNotNone(face); c.execute("DELETE FROM biometric_access_commands WHERE id=?",(face['id'],)); c.commit()
  self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'starting_face')
  with self.db.session() as c:
   fingerprint_before=c.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE device_user_id=? AND payload_json LIKE '%remote_enroll_bio_type%:1%'",(pin,)).fetchone()[0]
  finished=self.bio.start_enrollment(m['id'],enrollment_mode='fingerprint',actor_admin_user_id='admin-1')
  self.assertEqual((finished['phase'],finished['enrollmentMode']),('enabling_access','fingerprint'))
  with self.db.session() as c:
   self.assertEqual(c.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE device_user_id=? AND payload_json LIKE '%remote_enroll_bio_type%:1%'",(pin,)).fetchone()[0],fingerprint_before)
   self.assertEqual(c.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE device_user_id=? AND payload_json LIKE '%remote_enroll_bio_type%:9%'",(pin,)).fetchone()[0],0)
   self.assertEqual(c.execute("SELECT enrolled_status FROM biometric_person_mappings WHERE person_id=?",(m['id'],)).fetchone()[0],'registered')
  _,access=self.poll(); self.assertIn('DATA UPDATE userauthorize',access); self.assertNotIn('ENROLL_BIO',access)
  self.assertEqual(self.ack(access),(200,'OK')); self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'complete')

 def test_real_operational_failed_access_retries_only_authorization_after_cooldown(self):
  m=self.member('28'); self.bio.start_enrollment(m['id'],actor_admin_user_id='admin-1')
  _,wire=self.poll(); self.assertEqual(self.ack(wire),(200,'OK'))
  _,wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=1',wire); self.assertEqual(self.ack(wire),(200,'OK'))
  _,wire=self.poll(); self.assertIn('ENROLL_BIO TYPE=9',wire); self.assertEqual(self.ack(wire),(200,'OK'))
  _,wire=self.poll(); self.assertIn('DATA UPDATE userauthorize',wire); self.assertEqual(self.ack(wire,return_code=1),(200,'OK'))
  status=self.bio.enrollment_status(m['id']); self.assertEqual((status['phase'],status['failedStep']),('failed','access'))
  self.clock.value+=301; code,wire=self.poll(); self.assertEqual(code,200); self.assertIn('DATA UPDATE userauthorize',wire); self.assertNotIn('ENROLL_BIO',wire)
  self.assertEqual(self.ack(wire),(200,'OK')); self.assertEqual(self.bio.enrollment_status(m['id'])['phase'],'complete')

 def test_real_operational_unrelated_open_command_does_not_block_member(self):
  m=self.member('14')
  with self.db.session() as c:
   c.execute("INSERT INTO biometric_access_commands(id,device_id,device_serial,device_user_id,action,payload_json,state,created_at) VALUES ('block',?,?,'999','disable_user','{\"pin\":\"999\",\"enabled\":false}','pending',?)",(self.device['id'],self.device['deviceSerial'],self.clock.value)); c.commit()
  started=self.bio.start_enrollment(m['id'],enrollment_mode='fingerprint',finger_no=6,actor_admin_user_id='admin-1')
  self.assertEqual((started['phase'],started['enrollmentMode'],started['fingerNo']),('creating_pin','fingerprint',6))

 def _registered_mapping(self, member, pin, enabled):
  with self.db.session() as c:
   c.execute("INSERT INTO biometric_person_mappings(id,device_id,person_id,device_user_id,device_display_name,enabled,enrolled_status,created_at,updated_at) VALUES (?,?,?,?,?,1,'registered',?,?)",('map-'+pin,self.device['id'],member['id'],pin,member['displayName'],self.clock.value,self.clock.value))
   c.execute("INSERT INTO biometric_access_desired(device_id,person_id,device_user_id,display_name,enabled,valid_from,valid_until,updated_at) VALUES (?,?,?,?,?,?,?,?)",(self.device['id'],member['id'],pin,member['displayName'],1 if enabled else 0,None,None,self.clock.value)); c.commit()

 def test_operational_lifecycle_disables_expired_member_one_at_a_time(self):
  m=self.member('15'); self._registered_mapping(m,'700',True); self.clock.value += 40*86400
  code,wire=self.poll(); self.assertEqual(code,200); self.assertEqual(len(wire.splitlines()),1)
  self.assertIn('DATA DELETE userauthorize Pin=700',wire); self.assertNotIn('DATA DELETE user ',wire)
  self.assertEqual(self.ack(wire),(200,'OK'))
  with self.db.session() as c:
   self.assertEqual(c.execute("SELECT enabled FROM biometric_access_desired WHERE device_id=? AND device_user_id='700'",(self.device['id'],)).fetchone()[0],0)
   self.assertEqual(c.execute("SELECT enabled FROM biometric_person_mappings WHERE id='map-700'").fetchone()[0],1)

 def test_operational_lifecycle_enables_active_registered_member(self):
  m=self.member('16'); self._registered_mapping(m,'701',False)
  code,wire=self.poll(); self.assertEqual(code,200); self.assertEqual(len(wire.splitlines()),2)
  self.assertIn('DATA UPDATE user ',wire); self.assertIn('Pin=701',wire); self.assertIn('DATA UPDATE userauthorize',wire); self.assertNotIn('DATA DELETE',wire)
  self.assertEqual(self.ack(wire),(200,'OK'))

 def test_operational_lifecycle_ignores_not_registered_enrollment(self):
  m=self.member('17')
  with self.db.session() as c:
   c.execute("INSERT INTO biometric_person_mappings(id,device_id,person_id,device_user_id,device_display_name,enabled,enrolled_status,created_at,updated_at) VALUES ('map-702',?,?, '702',?,1,'not_registered',?,?)",(self.device['id'],m['id'],m['displayName'],self.clock.value,self.clock.value)); c.commit()
  code,wire=self.poll(); self.assertEqual(code,200); self.assertEqual(wire,'OK')

 def test_operational_lifecycle_processes_only_one_member_per_poll(self):
  a=self.member('18'); b=self.member('19'); self._registered_mapping(a,'703',True); self._registered_mapping(b,'704',True); self.clock.value += 40*86400
  code,wire=self.poll(); self.assertEqual(code,200); self.assertEqual(len(wire.splitlines()),1); self.assertIn('Pin=703',wire); self.assertNotIn('Pin=704',wire)
  self.assertEqual(self.ack(wire),(200,'OK'))
  code,wire=self.poll(); self.assertEqual(code,200); self.assertEqual(len(wire.splitlines()),1); self.assertIn('Pin=704',wire)

 def test_operational_lifecycle_retries_failed_disable_after_cooldown(self):
  m=self.member('20'); self._registered_mapping(m,'705',True); self.clock.value += 40*86400
  code,wire=self.poll(); self.assertEqual(code,200); self.assertIn('DATA DELETE userauthorize Pin=705',wire)
  cid=int(wire.split(':',2)[1]); status,body=self.bridge.handle(parse_adms_request('POST',f"/iclock/devicecmd?SN={self.device['deviceSerial']}",f'ID={cid}&Return=1&CMD=DATA DELETE'))
  self.assertEqual((status,body),(200,'OK')); code,wire=self.poll(); self.assertEqual(wire,'OK')
  self.clock.value += 301; code,wire=self.poll(); self.assertEqual(code,200); self.assertIn('DATA DELETE userauthorize Pin=705',wire); self.assertNotIn('DATA DELETE user ',wire)
 def test_renew_refresh_is_person_scoped_and_queues_reenable(self):
  target=self.member('21'); self._registered_mapping(target,'706',True); self.clock.value += 40*86400
  code,wire=self.poll(); self.assertEqual(code,200); self.assertIn('DATA DELETE userauthorize Pin=706',wire); self.assertEqual(self.ack(wire),(200,'OK'))
  other=self.member('22'); self._registered_mapping(other,'707',False)
  renewed=self.software.renew_membership(target['id'],{'planId':'plan-basic-monthly','amountPaidPaise':0,'paymentMethod':'cash'},actor_admin_user_id='admin-1')
  self.assertEqual(renewed['membership']['status'],'active')
  summary=self.bio.refresh_person_access(target['id'],actor_admin_user_id='admin-1')
  self.assertEqual((summary['checked'],summary['changed'],summary['commandsQueued']),(1,1,1))
  with self.db.session() as c:
   self.assertEqual(c.execute("SELECT enabled FROM biometric_access_desired WHERE device_user_id='706'").fetchone()[0],1)
   self.assertEqual(c.execute("SELECT enabled FROM biometric_access_desired WHERE device_user_id='707'").fetchone()[0],0)
   rows=c.execute("SELECT device_user_id,action,state FROM biometric_access_commands WHERE state='pending'").fetchall(); self.assertEqual([tuple(r) for r in rows],[('706','upsert_user','pending')])
  sync=next(row for row in self.bio.access_sync_status(device_id=self.device['id']) if row['deviceUserId']=='706')
  self.assertTrue(sync['commandCurrent']); self.assertFalse(sync['currentAccessAcked'])
  code,wire=self.poll(); self.assertEqual(code,200); self.assertIn('Pin=706',wire); self.assertNotIn('Pin=707',wire); self.assertIn('DATA UPDATE userauthorize',wire)
  self.assertEqual(self.ack(wire),(200,'OK'))
  sync=next(row for row in self.bio.access_sync_status(device_id=self.device['id']) if row['deviceUserId']=='706')
  self.assertTrue(sync['commandCurrent']); self.assertTrue(sync['currentAccessAcked'])
 def test_renew_refresh_defers_when_f09_stale_then_lifecycle_retries(self):
  target=self.member('23'); self._registered_mapping(target,'708',True); self.clock.value += 40*86400
  code,wire=self.poll(); self.assertEqual(code,200); self.assertIn('DATA DELETE userauthorize Pin=708',wire); self.assertEqual(self.ack(wire),(200,'OK'))
  renewed=self.software.renew_membership(target['id'],{'planId':'plan-basic-monthly','amountPaidPaise':0,'paymentMethod':'cash'},actor_admin_user_id='admin-1')
  self.assertEqual(renewed['membership']['status'],'active')
  with self.db.session() as c:
   c.execute("UPDATE biometric_devices SET status='online',last_seen_at=? WHERE id=?",(self.clock.value-121,self.device['id'])); c.commit()
  summary=self.bio.refresh_person_access(target['id'],actor_admin_user_id='admin-1')
  self.assertEqual((summary['checked'],summary['changed'],summary['commandsQueued']),(1,0,0))
  with self.db.session() as c:
   self.assertEqual(c.execute("SELECT enabled FROM biometric_access_desired WHERE device_user_id='708'").fetchone()[0],0)
   self.assertEqual(c.execute("SELECT count(*) FROM biometric_access_commands WHERE state IN ('pending','delivered')").fetchone()[0],0)
  code,wire=self.poll(); self.assertEqual(code,200); self.assertIn('Pin=708',wire); self.assertIn('DATA UPDATE userauthorize',wire); self.assertNotIn('DATA DELETE',wire)

 def test_lifecycle_repairs_stale_acked_command_for_current_desired(self):
  m=self.member('24'); self._registered_mapping(m,'709',True)
  with self.db.session() as c:
   mem=c.execute("SELECT starts_at,ends_at FROM memberships WHERE customer_id=? AND status='active'",(m['id'],)).fetchone()
   c.execute("UPDATE biometric_access_desired SET valid_from=?,valid_until=? WHERE device_user_id='709'",(mem['starts_at'],mem['ends_at']))
   stale=self.bio.access_sync._payload_json({'pin':'709','name':m['displayName'],'enabled':False,'valid_from':None,'valid_until':None})
   c.execute("INSERT INTO biometric_access_commands(id,device_id,device_serial,device_user_id,action,payload_json,state,return_code,created_at,completed_at) VALUES ('stale-709',?,?, '709','disable_user',?,'acked',0,?,?)",(self.device['id'],self.device['deviceSerial'],stale,self.clock.value,self.clock.value)); c.commit()
  code,wire=self.poll(); self.assertEqual(code,200); self.assertIn('Pin=709',wire); self.assertIn('DATA UPDATE userauthorize',wire); self.assertNotIn('DATA DELETE',wire)
  self.assertEqual(self.ack(wire),(200,'OK'))

 def test_lifecycle_does_not_duplicate_current_successful_ack(self):
  m=self.member('25'); self._registered_mapping(m,'710',True)
  with self.db.session() as c:
   mem=c.execute("SELECT starts_at,ends_at FROM memberships WHERE customer_id=? AND status='active'",(m['id'],)).fetchone()
   c.execute("UPDATE biometric_access_desired SET valid_from=?,valid_until=? WHERE device_user_id='710'",(mem['starts_at'],mem['ends_at']))
   payload=self.bio.access_sync._payload_json({'pin':'710','name':m['displayName'],'enabled':True,'valid_from':mem['starts_at'],'valid_until':mem['ends_at']})
   c.execute("INSERT INTO biometric_access_commands(id,device_id,device_serial,device_user_id,action,payload_json,state,return_code,created_at,completed_at) VALUES ('acked-710',?,?, '710','upsert_user',?,'acked',0,?,?)",(self.device['id'],self.device['deviceSerial'],payload,self.clock.value,self.clock.value)); c.commit()
  code,wire=self.poll(); self.assertEqual((code,wire),(200,'OK'))
  with self.db.session() as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE device_user_id='710'").fetchone()[0],1)
