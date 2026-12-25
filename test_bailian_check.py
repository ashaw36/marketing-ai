import json
import os
import unittest
from unittest.mock import patch

import presenter_provider as service


class BailianDiagnostics(unittest.TestCase):
    def test_diagnostics_never_returns_key(self):
        secret='sk-test-very-secret-value'
        with patch.dict(os.environ, {
            'PRESENTER_PROVIDER':'bailian',
            'PRESENTER_BAILIAN_KEY':secret,
            'PRESENTER_WORKSPACE':'demo-workspace',
        }, clear=False):
            report=service.diagnostics()
        text=json.dumps(report,ensure_ascii=False)
        self.assertTrue(report['configured'])
        self.assertTrue(report['key_present'])
        self.assertNotIn(secret,text)

    def test_check_connection_is_redacted_on_failure(self):
        secret='sk-test-very-secret-value'
        with patch.dict(os.environ, {
            'PRESENTER_PROVIDER':'bailian',
            'PRESENTER_BAILIAN_KEY':secret,
            'PRESENTER_WORKSPACE':'demo-workspace',
        }, clear=False), patch.object(service,'connection',side_effect=RuntimeError(secret)):
            report=service.check_connection()
        self.assertFalse(report['ready'])
        self.assertNotIn(secret,json.dumps(report,ensure_ascii=False))

    def test_unconfigured_check_has_no_endpoint(self):
        with patch.dict(os.environ, {
            'PRESENTER_PROVIDER':'off',
            'PRESENTER_BAILIAN_KEY':'',
            'PRESENTER_WORKSPACE':'',
        }, clear=False):
            report=service.check_connection()
        self.assertFalse(report['configured'])
        self.assertFalse(report['ready'])
        self.assertEqual(report['endpoint'],'')


if __name__=='__main__':
    unittest.main()
