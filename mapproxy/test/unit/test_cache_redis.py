# This file is part of the MapProxy project.
# Copyright (C) 2017 Omniscale <http://omniscale.de>
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import os
import time
from unittest import mock

import pytest

try:
    import redis
except ImportError:
    redis = None

from mapproxy.cache.redis import RedisCache
from mapproxy.cache.tile import Tile
from mapproxy.cache.tile_manager import TileManager
from mapproxy.grid.tile_grid import TileGrid
from mapproxy.image import ImageResult
from mapproxy.image.opts import ImageOptions
from mapproxy.srs import SRS
from mapproxy.test.unit.test_cache_tile import TileCacheTestBase, tile_image


@pytest.mark.skipif(not redis or not os.environ.get('MAPPROXY_TEST_REDIS'),
                    reason="redis package and MAPPROXY_TEST_REDIS env required")
class TestRedisCache(TileCacheTestBase):
    always_loads_metadata = False

    def setup_method(self):
        redis_host = os.environ['MAPPROXY_TEST_REDIS']
        self.host, self.port = redis_host.split(':')
        if os.environ.get('MAPPROXY_TEST_REDIS_TLS'):
            redis_host_tls = os.environ['MAPPROXY_TEST_REDIS_TLS']
            self.tls_host, self.tls_port = redis_host_tls.split(':')
        if os.environ.get('MAPPROXY_TEST_REDIS_AUTH'):
            redis_host_tls = os.environ['MAPPROXY_TEST_REDIS_AUTH']
            self.auth_host, self.auth_port = redis_host_tls.split(':')

        TileCacheTestBase.setup_method(self)

        self.cache = RedisCache(self.host, int(self.port), prefix='mapproxy-test', db=1)

    def teardown_method(self):
        for k in self.cache.r.keys('mapproxy-test-*'):
            self.cache.r.delete(k)

    def test_default_coverage(self):
        assert self.cache.coverage is None

    def test_expire(self):
        cache = RedisCache(self.host, int(self.port), prefix='mapproxy-test', db=1, ttl=0)
        t1 = self.create_tile(coord=(9382, 1234, 9))
        assert cache.store_tile(t1)
        time.sleep(0.1)
        t2 = Tile(t1.coord)
        assert cache.is_cached(t2)

        cache = RedisCache(self.host, int(self.port), prefix='mapproxy-test', db=1, ttl=0.05)
        t1 = self.create_tile(coord=(5382, 2234, 9))
        assert cache.store_tile(t1)
        time.sleep(0.1)
        t2 = Tile(t1.coord)
        assert not cache.is_cached(t2)

    def test_negative_ttl_does_not_cache(self):
        cache = RedisCache(self.host, int(self.port), prefix='mapproxy-test', db=1, ttl=-1)
        t1 = self.create_tile(coord=(5382, 2235, 9))
        assert cache.store_tile(t1)
        deadline = time.time() + 5
        while cache.is_cached(Tile(t1.coord)) and time.time() < deadline:
            time.sleep(0.01)
        assert not cache.is_cached(Tile(t1.coord))

    def test_tile_is_never_stored_without_expiry(self):
        cache = RedisCache(self.host, int(self.port), prefix='mapproxy-test', db=1, ttl=3600)
        t1 = self.create_tile(coord=(5382, 2236, 9))
        with mock.patch.object(cache.r, 'pexpire', side_effect=redis.exceptions.TimeoutError()):
            assert cache.store_tile(t1)
        assert 3590 * 1000 < cache.r.pttl(cache._key(t1)) <= 3600 * 1000

    def test_load_tile_with_metadata(self):
        cache = RedisCache(self.host, int(self.port), prefix='mapproxy-test', db=1, ttl=3600)
        t1 = self.create_tile(coord=(1234, 567, 9))
        data = t1.image_result.as_buffer().read()
        assert cache.store_tile(t1)

        loaded = []
        for _ in range(2):
            t = Tile(t1.coord)
            assert cache.load_tile(t, with_metadata=True)
            loaded.append((t.timestamp, t.size))
            time.sleep(1.1)

        timestamp, size = loaded[0]
        assert size == len(data)
        assert abs(timestamp - time.time()) <= 10
        assert loaded[0] == loaded[1]

    def test_load_tile_without_ttl_has_no_timestamp(self):
        t1 = self.create_tile(coord=(1234, 568, 9))
        assert self.cache.store_tile(t1)
        t = Tile(t1.coord)
        assert self.cache.load_tile(t, with_metadata=True)
        assert t.timestamp is None
        assert t.size == len(t1.image_result.as_buffer().read())

    def test_refresh_before_without_expiry(self):
        cache = RedisCache(self.host, int(self.port), prefix='mapproxy-test', db=1, ttl=0)
        tile_mgr = TileManager(TileGrid(SRS(4326), bbox=[-180, -90, 180, 90]), cache, [], 'png', locker=None)
        t1 = self.create_tile(coord=(1234, 569, 9))
        assert cache.store_tile(t1)
        tile_mgr._expire_timestamp = time.time()
        assert tile_mgr.is_cached(Tile(t1.coord))
        assert not tile_mgr.is_stale(Tile(t1.coord))

    def test_double_remove(self):
        tile = self.create_tile()
        self.create_cached_tile(tile)
        assert self.cache.remove_tile(tile)
        assert self.cache.remove_tile(tile)

    @pytest.mark.skipif(not redis or not os.environ.get('MAPPROXY_TEST_REDIS_TLS'),
                        reason="MAPPROXY_TEST_REDIS_TLS is required")
    def test_tls_authentication_enabled(self):
        print(os.curdir)
        ssl_certfile = 'mapproxy/test/unit/fixture/redis-client.crt'
        ssl_keyfile = 'mapproxy/test/unit/fixture/redis-client.key'
        ssl_ca_certs = 'mapproxy/test/unit/fixture/ca.crt'
        cache = RedisCache(
            self.tls_host, int(self.tls_port), prefix='mapproxy-test', db=1, ssl_certfile=ssl_certfile,
            ssl_keyfile=ssl_keyfile, ssl_ca_certs=ssl_ca_certs)
        assert cache.r.connection_pool.connection_kwargs['ssl_certfile'] == ssl_certfile
        assert cache.r.connection_pool.connection_kwargs['ssl_keyfile'] == ssl_keyfile
        assert cache.r.connection_pool.connection_kwargs['ssl_ca_certs'] == ssl_ca_certs
        t1 = self.create_tile(coord=(5382, 3234, 9))
        assert cache.store_tile(t1)
        time.sleep(0.1)
        t2 = Tile(t1.coord)
        assert cache.is_cached(t2)

    @pytest.mark.skipif(not redis or not os.environ.get('MAPPROXY_TEST_REDIS_TLS'),
                        reason="MAPPROXY_TEST_REDIS_TLS is required")
    def test_tls_authentication_disabled(self):
        cache = RedisCache(self.tls_host, int(self.tls_port), prefix='mapproxy-test', db=1)
        assert 'ssl_certfile' not in cache.r.connection_pool.connection_kwargs
        assert 'ssl_keyfile' not in cache.r.connection_pool.connection_kwargs
        assert 'ssl_ca_certs' not in cache.r.connection_pool.connection_kwargs
        assert not cache.r.connection_pool.connection_kwargs.get('ssl', False)
        t1 = self.create_tile(coord=(5382, 4234, 9))
        assert not cache.store_tile(t1)
        time.sleep(0.1)
        t2 = Tile(t1.coord)
        assert not cache.is_cached(t2)

    @pytest.mark.skipif(not redis or not os.environ.get('MAPPROXY_TEST_REDIS_AUTH'),
                        reason="MAPPROXY_TEST_REDIS_AUTH is required to test authentication")
    def test_user_password_authentication(self):
        username = 'test'
        password = 'pw4test'
        cache = RedisCache(
            self.auth_host, int(self.auth_port), prefix='mapproxy-test', db=1, username=username, password=password)
        assert cache.r.connection_pool.connection_kwargs['username'] == username
        assert cache.r.connection_pool.connection_kwargs['password'] == password
        t1 = self.create_tile(coord=(5382, 5234, 9))
        assert cache.store_tile(t1)
        t2 = Tile(t1.coord)
        assert cache.is_cached(t2)


@pytest.mark.skipif(not redis, reason="redis package required")
class TestRedisErrorHandling:
    """An unavailable Redis (timeout/connection error) must fall back gracefully
    — return False / not crash the worker — so MapProxy can use the next cache.
    Any other exception indicates a real defect and must propagate.

    StrictRedis connects lazily, so these run without a live server: we build a
    RedisCache and swap in a fake client that raises on every operation.
    """

    def _cache_with_client(self, client):
        cache = RedisCache('localhost', 6379, prefix='mapproxy-test', db=1)
        cache.r = client
        return cache

    def _stored_tile(self):
        return Tile((0, 0, 1),
                    ImageResult(tile_image, image_opts=ImageOptions(format='image/png')))

    def _client_raising(self, exc):
        client = mock.Mock()
        client.exists.side_effect = exc
        client.get.side_effect = exc
        client.set.side_effect = exc
        client.delete.side_effect = exc
        pipe = mock.Mock()
        pipe.execute.side_effect = exc
        client.pipeline.return_value = pipe
        return client

    @pytest.mark.parametrize('exc', [
        redis.exceptions.TimeoutError if redis else None,
        redis.exceptions.ConnectionError if redis else None,
    ])
    def test_unavailable_redis_falls_back(self, exc):
        cache = self._cache_with_client(self._client_raising(exc()))
        assert cache.is_cached(Tile((0, 0, 1))) is False
        assert cache.load_tile(Tile((0, 0, 1))) is False
        tile = self._stored_tile()
        assert cache.store_tile(tile) is False
        # a failed store must not leave the tile marked stored, otherwise a
        # fallback cache in a cascade would skip it
        assert tile.stored is False
        assert cache.remove_tile(Tile((0, 0, 1))) is False
        # metadata loading must not raise
        cache.load_tile_metadata(Tile((0, 0, 1)))

    def test_other_exception_propagates(self):
        cache = self._cache_with_client(self._client_raising(ValueError("boom")))
        with pytest.raises(ValueError):
            cache.is_cached(Tile((0, 0, 1)))
        with pytest.raises(ValueError):
            cache.load_tile(Tile((0, 0, 1)))
        with pytest.raises(ValueError):
            cache.store_tile(self._stored_tile())
        with pytest.raises(ValueError):
            cache.remove_tile(Tile((0, 0, 1)))
        with pytest.raises(ValueError):
            cache.load_tile_metadata(Tile((0, 0, 1)))


@pytest.mark.skipif(not redis, reason="redis package required")
def test_tile_expiring_during_refresh_check_is_not_stale():
    # PTTL returns -2 when the key expired after the EXISTS check.
    client = mock.Mock()
    client.exists.return_value = 1
    pipe = mock.Mock()
    pipe.execute.return_value = [-2, 0]
    client.pipeline.return_value = pipe
    cache = RedisCache('localhost', 6379, prefix='mapproxy-test', db=1, ttl=3600)
    cache.r = client
    tile_mgr = TileManager(TileGrid(SRS(4326), bbox=[-180, -90, 180, 90]), cache, [], 'png', locker=None)
    tile_mgr._expire_timestamp = time.time()
    assert tile_mgr.is_cached(Tile((0, 0, 1)))
    assert not tile_mgr.is_stale(Tile((0, 0, 1)))
