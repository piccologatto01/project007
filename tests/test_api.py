import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
import api

class ApiTests(unittest.TestCase):
    def setUp(self):
        api.CHECKS.clear()
        self.client = TestClient(api.app)

    def test_health(self):
        response = self.client.get('/health')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok'})

    def test_create_check(self):
        result = {
            'id': 1,
            'url': 'https://example.org/',
            'limit': 1,
            'depth': 0,
            'total': 1,
            'pending': 0,
            'counts': {'доступна': 1},
            'pages': [],
        }
        with patch('api.run_check', return_value=result):
            response = self.client.post('/checks', json={
                'url': 'https://example.org/',
                'limit': 1,
                'depth': 0,
            })

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['id'], 1)

    def test_invalid_limit(self):
        response = self.client.post('/checks', json={'limit': 0})

        self.assertEqual(response.status_code, 422)

    def test_unknown_check(self):
        response = self.client.get('/checks/1')

        self.assertEqual(response.status_code, 404)

if __name__ == '__main__':
    unittest.main()
