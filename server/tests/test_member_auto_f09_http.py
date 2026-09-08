import time, unittest
from server.tests.test_admin_software_http import running_server, prepare_owner, request_json, customer_payload

class MemberAutoF09HttpTests(unittest.TestCase):
 def test_owner_can_start_observe_automatic_enrollment(self):
  with running_server() as (server,base):
   _,headers=prepare_owner(server,base)
   status,created=request_json(base,'/api/admin/customers',method='POST',body=customer_payload(phone='+919876543219'),headers=headers); self.assertEqual(status,201); person=created['customer']['id']
   status,device=request_json(base,'/api/admin/biometric/devices',method='POST',body={'name':'Enrollment Simulator','vendor':'zkteco','model':'F09','deviceIdentifier':'sim-http','deviceSerial':'SIM-HTTP-ENROLL','connectionMode':'adms','timezone':'Asia/Kolkata'},headers=headers); self.assertEqual(status,201); did=device['device']['id']
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}/start',method='POST',headers=headers); self.assertEqual(status,200); pin=payload['enrollment']['deviceUserId']; self.assertEqual(payload['enrollment']['phase'],'creating_pin')
   status,payload=request_json(base,f'/api/admin/biometric/devices/{did}/access-simulate',method='POST',headers=headers); self.assertEqual(status,200); self.assertIn('DATA UPDATE user ',payload['wireCommands'][0])
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}',headers=headers); self.assertEqual(payload['enrollment']['phase'],'enrolling_fingerprint')
   status,payload=request_json(base,f'/api/admin/biometric/devices/{did}/access-simulate',method='POST',headers=headers); self.assertEqual(status,200); self.assertIn('ENROLL_BIO TYPE=1',payload['wireCommands'][0])
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}',headers=headers); self.assertEqual(payload['enrollment']['phase'],'enrolling_face')
   status,payload=request_json(base,f'/api/admin/biometric/devices/{did}/access-simulate',method='POST',headers=headers); self.assertEqual(status,200); self.assertIn('ENROLL_BIO TYPE=9',payload['wireCommands'][0])
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}',headers=headers); self.assertEqual(payload['enrollment']['phase'],'enabling_access')
   status,payload=request_json(base,f'/api/admin/biometric/devices/{did}/access-simulate',method='POST',headers=headers); self.assertEqual(status,200); self.assertEqual(len(payload['wireCommands']),2); self.assertIn('userauthorize',payload['wireCommands'][1])
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}',headers=headers); self.assertEqual(payload['enrollment']['phase'],'complete')

 def test_owner_can_choose_fingerprint_only_via_http(self):
  with running_server() as (server,base):
   _,headers=prepare_owner(server,base)
   status,created=request_json(base,'/api/admin/customers',method='POST',body=customer_payload(phone='+919876543218'),headers=headers); self.assertEqual(status,201); person=created['customer']['id']
   status,device=request_json(base,'/api/admin/biometric/devices',method='POST',body={'name':'Enrollment Simulator','vendor':'zkteco','model':'F09','deviceIdentifier':'sim-http-finger','deviceSerial':'SIM-HTTP-FINGER','connectionMode':'adms','timezone':'Asia/Kolkata'},headers=headers); self.assertEqual(status,201); did=device['device']['id']
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}/start',method='POST',body={'mode':'fingerprint','fingerNo':6},headers=headers); self.assertEqual(status,200); self.assertEqual((payload['enrollment']['enrollmentMode'],payload['enrollment']['fingerNo']),('fingerprint',6))
   request_json(base,f'/api/admin/biometric/devices/{did}/access-simulate',method='POST',headers=headers)
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}',headers=headers); self.assertEqual((payload['enrollment']['phase'],payload['enrollment']['fingerNo']),('enrolling_fingerprint',6))
   status,payload=request_json(base,f'/api/admin/biometric/devices/{did}/access-simulate',method='POST',headers=headers); self.assertTrue(all('TYPE=9' not in line for line in payload['wireCommands'])); self.assertTrue(any('TYPE=1' in line and '\tNO=6\t' in line for line in payload['wireCommands']))
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}',headers=headers); self.assertEqual(payload['enrollment']['phase'],'enabling_access')

if __name__=='__main__': unittest.main()
