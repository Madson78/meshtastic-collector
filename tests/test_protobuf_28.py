"""Проверка, что vendored-протобафы содержат поля Meshtastic 2.8."""

import base64
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'vendor'))

from google.protobuf import json_format
from meshtastic.protobuf import mesh_pb2, portnums_pb2


class Protobuf28Tests(unittest.TestCase):
    def test_data_has_xeddsa_signature(self):
        self.assertIn('xeddsa_signature', mesh_pb2.Data.DESCRIPTOR.fields_by_name)
        data = mesh_pb2.Data()
        data.portnum = portnums_pb2.PortNum.TEXT_MESSAGE_APP
        data.payload = b'hi'
        data.xeddsa_signature = b'\x01' * 64
        as_dict = json_format.MessageToDict(data)
        self.assertEqual(as_dict['xeddsaSignature'],
                         base64.b64encode(b'\x01' * 64).decode())

    def test_routing_has_ack_proof(self):
        self.assertIn('ack_proof', mesh_pb2.Routing.DESCRIPTOR.fields_by_name)
        routing = mesh_pb2.Routing()
        routing.ack_proof = b'\x02' * 8
        as_dict = json_format.MessageToDict(routing)
        self.assertEqual(as_dict['ackProof'], 'AgICAgICAgI=')

    def test_meshpacket_pki_flag(self):
        self.assertIn('pki_encrypted', mesh_pb2.MeshPacket.DESCRIPTOR.fields_by_name)
        packet = mesh_pb2.MeshPacket()
        packet.pki_encrypted = True
        self.assertTrue(json_format.MessageToDict(packet)['pkiEncrypted'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
