"""Тесты таблицы маршрутов API (api_routes)."""

import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import api
import api_routes


class RouteTableTests(unittest.TestCase):
    def test_all_handlers_exist(self):
        for route in api_routes.GET_ROUTES + api_routes.POST_ROUTES:
            with self.subTest(route=route.path, handler=route.handler):
                self.assertTrue(hasattr(api.ApiHandler, route.handler),
                                f'нет метода ApiHandler.{route.handler}')

    def test_no_duplicate_routes(self):
        for name, routes in (('GET', api_routes.GET_ROUTES),
                             ('POST', api_routes.POST_ROUTES)):
            keys = [(r.path, r.mode) for r in routes]
            with self.subTest(method=name):
                self.assertEqual(len(keys), len(set(keys)), 'дубли маршрутов')

    def test_packets_ports_is_before_packets(self):
        paths = [r.path for r in api_routes.PACKETS_GET]
        self.assertLess(paths.index('/api/packets/ports'), paths.index('/api/packets'))

    def test_match_modes(self):
        self.assertTrue(api_routes.Route('/x', 'h').matches('/x'))
        self.assertFalse(api_routes.Route('/x', 'h').matches('/x/y'))

        prefix = api_routes.Route('/api/packets', 'h', mode='prefix')
        self.assertTrue(prefix.matches('/api/packets'))
        self.assertTrue(prefix.matches('/api/packets?limit=1'))

        query = api_routes.Route('/traceroutes', 'h', mode='exact_or_query')
        self.assertTrue(query.matches('/traceroutes'))
        self.assertTrue(query.matches('/traceroutes?node_id=!abc'))
        self.assertFalse(query.matches('/traceroutesXYZ'))

    def test_updater_action_route(self):
        route = next(r for r in api_routes.POST_ROUTES if r.arg == 'last_segment')
        self.assertTrue(route.matches('/api/updater/check'))
        self.assertEqual('/api/updater/check'.rsplit('/', 1)[-1], 'check')


class DispatchTests(unittest.TestCase):
    def _handler(self, path):
        handler = api.ApiHandler.__new__(api.ApiHandler)
        handler.path = path
        handler.result = None
        handler._json = lambda data, code=200: setattr(handler, 'result', (data, code))
        return handler

    def test_unknown_path_returns_404(self):
        handler = self._handler('/no/such/route')
        handler._dispatch(api_routes.GET_ROUTES)
        self.assertEqual(handler.result, ({'error': 'not found'}, 404))

    def test_ping_dispatch(self):
        handler = self._handler('/ping')
        handler.client_address = ('127.0.0.1', 0)
        handler._dispatch(api_routes.GET_ROUTES)
        data, code = handler.result
        self.assertEqual(code, 200)
        self.assertEqual(data['status'], 'ok')


if __name__ == '__main__':
    unittest.main(verbosity=2)
