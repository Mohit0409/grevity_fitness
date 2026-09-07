import time, unittest
from server.tests.test_admin_software_http import running_server, prepare_owner, request_json, customer_payload

class MemberAutoF09HttpTests(unittest.TestCase):
 def test_owner_can_start_observe_and_complete_enrollment(self):
  with running_server() as (server,base):
   _,headers=prepare_owner(server,base)
   status,created=request_json(base,'/api/admin/customers',method='POST',body=customer_payload(phone='+919876543219'),headers=headers); self.assertEqual(status,201); person=created['customer']['id']
   status,device=request_json(base,'/api/admin/biometric/devices',method='POST',body={'name':'Enrollment Simulator','vendor':'zkteco','model':'F09','deviceIdentifier':'sim-http','deviceSerial':'SIM-HTTP-ENROLL','connectionMode':'adms','timezone':'Asia/Kolkata'},headers=headers); self.assertEqual(status,201); did=device['device']['id']
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}/start',method='POST',headers=headers); self.assertEqual(status,200); pin=payload['enrollment']['deviceUserId']; self.assertEqual(payload['enrollment']['phase'],'creating_pin')
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}',headers=headers); self.assertEqual(status,200); self.assertEqual(payload['enrollment']['deviceUserId'],pin)
   status,payload=request_json(base,f'/api/admin/biometric/devices/{did}/access-simulate',method='POST',headers=headers); self.assertEqual(status,200); self.assertEqual(len(payload['wireCommands']),1); self.assertNotIn('userauthorize',payload['wireCommands'][0])
   server.biometric_service.record_event(did,{'deviceUserId':pin,'eventTime':int(time.time()),'verificationType':'fingerprint','attendanceState':'check-in'},source='adms')
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}',headers=headers); self.assertEqual(payload['enrollment']['phase'],'biometric_verified')
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}/complete',method='POST',headers=headers); self.assertEqual(status,200); self.assertEqual(payload['enrollment']['phase'],'enabling_access')
   status,payload=request_json(base,f'/api/admin/biometric/devices/{did}/access-simulate',method='POST',headers=headers); self.assertEqual(status,200); self.assertEqual(len(payload['wireCommands']),2); self.assertIn('userauthorize',payload['wireCommands'][1])
   status,payload=request_json(base,f'/api/admin/biometric/enrollment/{person}',headers=headers); self.assertEqual(payload['enrollment']['phase'],'complete')

if __name__=='__main__': unittest.main()
