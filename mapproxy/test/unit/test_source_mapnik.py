# This file is part of the MapProxy project.
# Copyright (C) 2026 terrestris <https://terrestris.de>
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

import pytest

from mapproxy.source import mapnik as mapnik_source
from mapproxy.srs import SRS


class FakeMapnik:
    def __init__(self, supports_init):
        self.supports_init = supports_init

    def Projection(self, srs):
        if not self.supports_init:
            raise RuntimeError("failed to initialize projection with: '%s'" % srs)


@pytest.fixture
def fake_mapnik(monkeypatch):
    def install(supports_init):
        monkeypatch.setattr(mapnik_source, 'mapnik', FakeMapnik(supports_init))
        mapnik_source._mapnik_srs_prefix.cache_clear()
    yield install
    mapnik_source._mapnik_srs_prefix.cache_clear()


@pytest.mark.parametrize('supports_init,srs_code,expected', [
    (True, 'EPSG:3857', '+init=epsg:3857'),
    (True, 'CRS:84', '+init=epsg:4326'),
    (False, 'EPSG:3857', 'epsg:3857'),
    (False, 'EPSG:25832', 'epsg:25832'),
    (False, 'CRS:84', 'epsg:4326'),
])
def test_mapnik_srs(fake_mapnik, supports_init, srs_code, expected):
    fake_mapnik(supports_init)
    assert mapnik_source.mapnik_srs(SRS(srs_code)) == expected


def test_map_obj_not_shared_between_renders(monkeypatch):
    # Mapnik maps are not thread-safe, two renders at the same time need two maps, see #1373
    monkeypatch.setattr(mapnik_source.MapnikSource, '_create_map_obj', lambda self, mapfile, pid: object())
    source = mapnik_source.MapnikSource('mapnik.xml')
    first = source.map_obj('a.xml')
    second = source.map_obj('a.xml')
    assert first is not second
    assert source.map_obj('b.xml') not in (first, second)

    source._release_map_obj('a.xml', first)
    assert source.map_obj('a.xml') is first


def test_map_obj_shared_for_renderd(monkeypatch):
    # renderd renders with a single thread and keeps one map per mapfile
    monkeypatch.setattr(mapnik_source.MapnikSource, '_create_map_obj', lambda self, mapfile, pid: object())
    source = mapnik_source.MapnikSource('mapnik.xml', reuse_map_objects=True)
    assert source.map_obj('a.xml') is source.map_obj('a.xml')
