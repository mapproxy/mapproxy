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

from __future__ import absolute_import

import hashlib
import time
from io import BytesIO
from typing import Optional, cast

from mapproxy.cache.tile import Tile, TileCollection
from mapproxy.image import ImageResult
from mapproxy.cache.base import (
    TileCacheBase,
    tile_buffer,
)
from mapproxy.util.coverage import Coverage

try:
    import redis  # type: ignore
except ImportError:
    redis = None  # type: ignore


import logging

log = logging.getLogger(__name__)


class RedisCache(TileCacheBase):
    def __init__(
        self,
        host,
        port,
        prefix,
        ttl=0,
        db=0,
        username=None,
        password=None,
        coverage: Optional[Coverage] = None,
        ssl_certfile=None,
        ssl_keyfile=None,
        ssl_ca_certs=None,
    ):
        super().__init__(coverage)

        if redis is None:
            raise ImportError("Redis backend requires 'redis' package.")

        self.ssl_certfile = ssl_certfile
        self.ssl_keyfile = ssl_keyfile
        self.ssl_ca_certs = ssl_ca_certs

        self.prefix = prefix
        # str(username) => if not set defaults to None
        md5 = hashlib.new(
            "md5",
            (host + str(port) + prefix + str(db)).encode("utf-8"),
            usedforsecurity=False,
        )
        self.lock_cache_id = "redis-" + md5.hexdigest()
        self.ttl = ttl
        # Enable SSL only if certificate and key are provided (CA certificates are not mandatory, but if provided use
        # them)
        ssl_enabled = all([self.ssl_certfile, self.ssl_keyfile])
        ssl_certfile = self.ssl_certfile if ssl_enabled else None
        ssl_keyfile = self.ssl_keyfile if ssl_enabled else None
        ssl_ca_certs = self.ssl_ca_certs if ssl_enabled and self.ssl_ca_certs else None
        self.r = redis.StrictRedis(
            host=host,
            port=port,
            username=username,
            password=password,
            db=db,
            ssl_certfile=ssl_certfile,
            ssl_keyfile=ssl_keyfile,
            ssl_ca_certs=ssl_ca_certs,
            ssl=ssl_enabled,
        )

    def _key(self, tile):
        x, y, z = tile.coord
        return self.prefix + "-%d-%d-%d" % (z, x, y)

    def is_cached(self, tile: Tile, dimensions=None) -> bool:
        if tile.coord is None or tile.image_result:
            return True
        key = self._key(tile)

        try:
            log.debug("exists_key, key: %s" % key)
            # exists() returns an int (0/1); convert to a real bool so the
            # declared -> bool return type holds and `is False` checks work.
            return bool(self.r.exists(key))
        except redis.exceptions.TimeoutError as e:
            log.error("REDIS:exists_key timeout error, returning false. %s" % e)
            return False
        except redis.exceptions.ConnectionError as e:
            log.error("Error during connection %s" % e)
            return False

    def store_tile(self, tile: Tile, dimensions=None) -> bool:
        if tile.stored:
            return True
        key = self._key(tile)

        with tile_buffer(tile) as buf:
            data = buf.read()

        try:
            log.debug("store_key, key: %s" % key)
            # TODO: according to documentation set returns an Awaitable
            r = cast(bool, self.r.set(key, data))
            if self.ttl:
                # use ms expire times for unit-tests
                self.r.pexpire(key, int(self.ttl * 1000))
        except redis.exceptions.TimeoutError as e:
            log.error("REDIS:store_key timeout error, returning false. %s" % e)
            # tile_buffer() set tile.stored=True; undo it so a fallback cache
            # in a cascade still attempts to store the tile.
            tile.stored = False
            return False
        except redis.exceptions.ConnectionError as e:
            log.error("Error during connection %s" % e)
            tile.stored = False
            return False

        return r

    def load_tile(self, tile: Tile, with_metadata=False, dimensions=None) -> bool:
        if tile.image_result or tile.coord is None:
            return True
        key = self._key(tile)

        try:
            log.debug("get_key, key: %s" % key)
            tile_data = self.r.get(key)
            if tile_data:
                # TODO: according to documentation get returns an Awaitable
                tile.image_result = ImageResult(BytesIO(cast(bytes, tile_data)))
                if with_metadata:
                    self.load_tile_metadata(tile)
                return True
            return False
        except redis.exceptions.TimeoutError as e:
            log.error("REDIS:get_key timeout error, returning false. %s" % e)
            return False
        except redis.exceptions.ConnectionError as e:
            log.error("Error during connection %s" % e)
            return False

    def load_tiles(self, tiles: TileCollection, with_metadata=False, dimensions=None) -> bool:
        missing = [tile for tile in tiles if tile.is_missing()]
        if not missing:
            return True
        keys = [self._key(tile) for tile in missing]

        try:
            log.debug("get_keys, keys: %s" % keys)
            pipe = self.r.pipeline(transaction=False)
            pipe.mget(keys)
            if with_metadata:
                for key in keys:
                    pipe.pttl(key)
            found, *remaining = pipe.execute()
        except redis.exceptions.RedisError as e:
            # Without this, the tiles still exist for is_cached() and the map would be blank.
            log.warning("REDIS:get_keys error, loading tiles one by one. %s" % e)
            return super().load_tiles(tiles, with_metadata, dimensions=dimensions)

        for i, (tile, tile_data) in enumerate(zip(missing, found)):
            if tile_data:
                tile.image_result = ImageResult(BytesIO(tile_data))
                if with_metadata:
                    self._set_metadata(tile, len(tile_data), remaining[i])
        return all(found)

    def _set_metadata(self, tile: Tile, size: int, remaining_ms: int):
        if size:
            tile.size = size
        # The creation time is only known from the remaining TTL; without an expiry it stays unset.
        # Rounded so that repeated loads give the same value (and the same ETag).
        if self.ttl and remaining_ms >= 0:
            tile.timestamp = round(time.time() - (self.ttl - remaining_ms / 1000))

    def load_tile_metadata(self, tile: Tile, dimensions=None):
        if tile.timestamp:
            return
        try:
            pipe = self.r.pipeline()
            pipe.pttl(self._key(tile))
            pipe.strlen(self._key(tile))
            remaining_ms, size = pipe.execute()
            self._set_metadata(tile, size, remaining_ms)
        except (
            redis.exceptions.TimeoutError,
            redis.exceptions.ConnectionError,
        ) as e:
            log.error("REDIS:load_tile_metadata error %s" % e)
            # Fail silently so the worker doesn't crash.
            pass

    def remove_tile(self, tile: Tile, dimensions=None):
        if tile.coord is None:
            return True

        key = self._key(tile)
        try:
            self.r.delete(key)
            return True
        except (
            redis.exceptions.TimeoutError,
            redis.exceptions.ConnectionError,
        ) as e:
            log.error("REDIS:remove_tile error %s" % e)
            return False
